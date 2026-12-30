"""Journal-only chart renderer. Never changes the bot's analysis or Telegram charts."""
from __future__ import annotations

import bisect
import datetime as dt
import io
import math
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

FRAMES = {"288m":17280, "H4":14400, "H1":3600, "M15":900, "M5":300}
NATIVE = {
    "288m":("288m","m15",38), "H4":("h4","h1",44),
    "H1":("h1","m5",44), "M15":("m15","m1",44),
    "M5":("m5","m1",44),
}
# Период сигнального ТФ в секундах (старший -> младший).
SIGNAL_TF_SECONDS = {"D1":86400, "288m":17280, "H4":14400, "H1":3600, "M15":900, "M5":300}


def normalize_signal_tf(value):
    raw = str(value or "").strip()
    if not raw:
        return ""
    token = raw.split()[0].upper().replace("М", "M")
    if token in ("288", "288M"):
        return "288m"
    for key in SIGNAL_TF_SECONDS:
        if key.upper() == token:
            return key
    return token


def format_price(asset, price):
    """Цена с точностью актива (как в Telegram-сигналах и ict_engine._fmt_p)."""
    from ict_engine import price_decimals
    return f"{float(price):.{price_decimals(asset, float(price))}f}"


def frames_for_signal(sig):
    """Journal chart timeframes for a signal card (original bot PNG adds the signal TF).

    D1 signals show only the D1 original chart plus H4; other timeframes show
    the signal timeframe and lower ones (no higher TFs).
    """
    tf = normalize_signal_tf(getattr(sig, "entry_timeframe", ""))
    if tf == "D1":
        return ["H4"]
    limit = SIGNAL_TF_SECONDS.get(tf)
    if limit is None:
        return list(FRAMES)
    return [name for name, seconds in FRAMES.items() if seconds <= limit]
MSK = dt.timezone(dt.timedelta(hours=3))


@dataclass
class Frame:
    name: str
    seconds: int
    bars: list
    segments: list
    labels: list
    fvgs: list
    sweeps: list
    note: str
    structure: list = field(default_factory=list)


def signal_levels(sig) -> dict:
    levels = dict(entry=float(sig.entry_price), sl=float(sig.stop_loss),
                  tp1=float(sig.tp1), tp2=float(sig.tp2), tp3=float(sig.tp3))
    if not all(math.isfinite(x) and x > 0 for x in levels.values()):
        raise ValueError("Invalid signal levels")
    e, s, a, b, c = (levels[k] for k in ("entry","sl","tp1","tp2","tp3"))
    if not ((sig.direction == 1 and s < e < a < b < c) or
            (sig.direction == -1 and s > e > a > b > c)):
        raise ValueError("Invalid signal direction/levels")
    return levels


def target_rr(levels):
    risk=abs(levels["entry"]-levels["sl"])
    return tuple(abs(levels[t]-levels["entry"])/risk for t in ("tp1","tp2","tp3"))


def aggregate_m3(bars, cutoff):
    """Only complete actual M1 groups; no fabricated candles or gap filling."""
    buckets={}
    for b in bars:
        ts=int(b.timestamp)
        if ts+60 <= cutoff and ts%60 == 0:
            buckets.setdefault(ts//180*180,{})[ts]=b
    out=[]
    for start, group in sorted(buckets.items()):
        if sorted(group)!=[start,start+60,start+120] or start+180>cutoff:
            continue
        a,b,c=(group[start+n] for n in (0,60,120))
        out.append(SimpleNamespace(timestamp=start,open=a.open,high=max(a.high,b.high,c.high),
            low=min(a.low,b.low,c.low),close=c.close,volume=sum(v.volume for v in (a,b,c))))
    return out


def wave_overlay(chart, report, cutoff):
    """Use the exact original wave endpoints and report labels, no new count."""
    points={p.time_unit:p.timestamp for p in chart.points}
    segments=[]
    for m in chart.monowaves:
        if m.start_ts <= cutoff and m.end_ts <= cutoff:
            segments.append((m.start_ts,m.start_price,m.end_ts,m.end_price,m.position_tag))
    labels=[]
    pattern=getattr(report,"primary_pattern",None)
    if pattern:
        for unit,price,label in pattern.labels:
            ts=points.get(unit)
            if ts is not None and ts<=cutoff:
                labels.append((ts,float(price),str(label)))
    return segments,labels


def structural_levels(report):
    pattern=getattr(report,"primary_pattern",None)
    out=[]
    if pattern:
        for attr,name in (("invalidation_price","Pattern invalidation"),("projected_target","Pattern target")):
            value=getattr(pattern,attr,None)
            if value is not None and math.isfinite(value) and value>0:
                out.append((float(value),name))
    return out


def capture_frames(analysis,sig,names=None):
    d=analysis.data
    cutoff=sig.created_ts
    out=[]
    allowed=set(frames_for_signal(sig))
    for name,seconds in FRAMES.items():
        if names is not None:
            if name not in names:
                continue
        elif name not in allowed:
            continue
        key=name.lower()
        bars=getattr(d,"bars_"+key,None) or []
        unique={b.timestamp:b for b in bars if b.timestamp<=cutoff}
        bars=[unique[k] for k in sorted(unique)][-150:]
        segs=[]; labels=[]; structure=[]
        note="No native wave report for this timeframe"
        if name in NATIVE:
            key,sub,target=NATIVE[name]
            report=getattr(analysis,"neo_"+key,None)
            chart=getattr(analysis,"chart_"+key,None)
            if report is not None:
                if chart is None:
                    # ICT computes these charts internally but returns only its report.
                    # Recreate the same coordinate map from the same immutable input.
                    from wave_chart import build_wave_chart
                    chart=build_wave_chart(getattr(d,"bars_"+key),name,seconds,
                        sub_bars=getattr(d,"bars_"+sub),target_monowaves=target)
                segs,labels=wave_overlay(chart,report,cutoff)
                structure=structural_levels(report)
                pattern=report.primary_pattern
                note=(str(getattr(pattern,"name_ru","Original bot pattern")) if pattern
                      else str(getattr(report,"phase_label_ru","No primary pattern")))
        zones=[]
        sweeps=[]
        out.append(Frame(name,seconds,bars,segs,labels,zones,sweeps,note,structure))
    return out


def _font(size,bold=False):
    from PIL import ImageFont
    suffix="-Bold" if bold else ""
    for path in (f"/usr/share/fonts/truetype/dejavu/DejaVuSans{suffix}.ttf",
                 f"DejaVuSans{suffix}.ttf"):
        try: return ImageFont.truetype(path,size)
        except OSError: pass
    return ImageFont.load_default(size=size)


def _trim(text,n):
    text=str(text).replace("\n"," ").replace("\r"," ")
    return text if len(text)<=n else text[:n-1]+"…"


def render_chart(frame,sig,method,source,*,stop=None):
    from PIL import Image, ImageDraw
    levels=signal_levels(sig)
    ratios=target_rr(levels)
    fut=getattr(sig,"futures_stop_loss",None)
    bars=frame.bars
    if not bars:
        raise ValueError(f"No data for {frame.name}")
    W,H=1800,1020
    im=Image.new("RGB",(W,H),"#101826")
    draw=ImageDraw.Draw(im)
    fg="#e1e9f2"; faint="#a9bacd"; grid="#29374a"; turquoise="#32d2b0"; red="#ff6b79"; gold="#f4c864"; green="#69d99e"
    title=_font(34,True); sub=_font(20); normal=_font(18); small=_font(15); bold=_font(19,True)
    stamp=dt.datetime.fromtimestamp(stop["observed"] if stop else sig.created_ts,MSK)
    draw.text((32,24),f"{sig.asset}  /  {frame.name}  /  {'LONG' if sig.direction==1 else 'SHORT'}",font=title,fill=fg)
    draw.text((32,73),_trim(f"{method}   •   Original analysis feed: {source}   •   {len(bars)} candles   •   MSK (UTC+3)",130),font=sub,fill=faint)
    draw.text((32,108),_trim(frame.note,145),font=normal,fill=gold)
    # Candle area uses actual source prices; stop and targets here are spot/source values.
    left,top,right,bottom=100,156,1475,828
    first,last=bars[0].timestamp,bars[-1].timestamp
    times=[b.timestamp for b in bars]
    def index(ts):
        i=bisect.bisect_right(times,ts)-1
        if i<0: return -1
        return float(i)+min(0.9,max(0.,(ts-times[i])/frame.seconds))
    step=(right-left)/(len(bars)+14)
    def x(i): return left+(i+.5)*step
    signal_i=min(len(bars)+3.,len(bars)-1+max(0.,((stop["observed"] if stop else sig.created_ts)-last)/frame.seconds))
    sx=x(signal_i)
    endx=right-8
    visible=lambda ts: first<=ts<=sig.created_ts
    p=[v for b in bars for v in (b.low,b.high)]+list(levels.values())
    lo=min(p); hi=max(p)
    if lo<=0: raise ValueError("Nonpositive chart price")
    from ict_engine import price_decimals
    dec=max(price_decimals(sig.asset, v) for v in p)
    def fp(value): return f"{float(value):.{dec}f}"
    ymin,ymax=math.log2(lo),math.log2(hi)
    pad=max((ymax-ymin)*.075,.0015)
    ymin-=pad; ymax+=pad
    def y(price): return bottom-(math.log2(price)-ymin)/(ymax-ymin)*(bottom-top)
    def inside(price): return price>0 and top<=y(price)<=bottom
    for j in range(7):
        yy=top+j*(bottom-top)/6
        pp=2**(ymax-j*(ymax-ymin)/6)
        draw.line((left,yy,right,yy),fill=grid,width=1)
        draw.text((left-8,yy),fp(pp),font=small,fill=faint,anchor="rm")
    tick_indices=sorted(set(round(i*(len(bars)-1)/5) for i in range(6)))
    for i in tick_indices:
        xx=x(i); draw.line((xx,top,xx,bottom),fill=grid,width=1)
        fmt="%d.%m" if frame.seconds>=3600 else "%d.%m %H:%M"
        label=dt.datetime.fromtimestamp(times[i],MSK).strftime(fmt)
        draw.text((xx,bottom+15),label,font=small,fill=faint,anchor="mt")
    # Existing FVG bounds only; no recomputed signals or artificial shapes.
    for ts,low,high,direction in frame.fvgs:
        if not (inside(low) and inside(high)): continue
        xx=max(left,x(max(0,index(ts))))
        draw.rectangle((xx,y(high),sx,y(low)),fill="#163a3b" if direction==1 else "#413044")
        draw.text((xx+4,y(high)+3),"FVG",font=small,fill=turquoise if direction==1 else red)
    # Actual spot/source-level trade box; no futures level shifted onto spot.
    for a,b,col in (("sl","entry","#43252e"),("entry","tp3","#193e35")):
        ya,yb=sorted((y(levels[a]),y(levels[b])))
        draw.rectangle((sx,ya,endx,yb),fill=col)
    for i,b in enumerate(bars):
        xx=x(i)
        col=turquoise if b.close>=b.open else red
        draw.line((xx,y(b.high),xx,y(b.low)),fill=col,width=2)
        draw.rectangle((xx-max(1.5,step*.29),min(y(b.open),y(b.close)),
                        xx+max(1.5,step*.29),max(min(y(b.open),y(b.close))+2,max(y(b.open),y(b.close)))),fill=col)
    for p0,direction in frame.sweeps:
        if inside(p0):
            yy=y(p0); col=turquoise if direction==1 else red
            draw.line((left,yy,sx,yy),fill=col,width=1)
            draw.text((left+5,yy-22),"Bot liquidity sweep",font=small,fill=col,stroke_width=2,stroke_fill="#101826")
    for price,label in frame.structure:
        if inside(price):
            yy=y(price)
            for xx in range(left,int(sx),24): draw.line((xx,yy,min(xx+6,sx),yy),fill="#8da8e8",width=1)
            draw.text((left+8,yy-5),f"{label}: {fp(price)}",font=small,fill="#b1c6ff",
                      stroke_width=2,stroke_fill="#101826",anchor="ls")
    for ts,price,label in frame.labels:
        if visible(ts) and inside(price):
            xx,yy=x(index(ts)),y(price)
            draw.ellipse((xx-4,yy-4,xx+4,yy+4),fill=gold)
            draw.text((xx,yy-9),str(label),font=bold,fill=gold,stroke_width=2,stroke_fill="#101826",anchor="ms")
    # Level lines and adaptive price tags avoid overlaps on wide timeframes.
    pos=[]
    tags=(("entry",gold,"Entry"),("sl",red,"SL spot"),("tp1",green,f"TP1 · {ratios[0]:.2f}R"),
           ("tp2",green,f"TP2 · {ratios[1]:.2f}R"),("tp3",green,f"TP3 · {ratios[2]:.2f}R"))
    for key,col,txt in tags:
        yy=y(levels[key])
        for xx in range(left,right,18): draw.line((xx,yy,min(xx+10,right),yy),fill=col,width=2)
        pos.append((yy,col,f"{txt}  {fp(levels[key])}"))
    pos.sort()
    cursor=top-34
    rows=[]
    for yy,col,txt in pos:
        row=max(yy,cursor+37); rows.append([yy,row,col,txt]); cursor=row
    excess=max(0,rows[-1][1]-(bottom-10)) if rows else 0
    for yy,row,col,txt in rows:
        row-=excess
        draw.line((right-3,yy,right+32,row),fill=col,width=2)
        draw.rounded_rectangle((right+34,row-16,W-18,row+16),radius=5,fill="#1c2a3b",outline=col,width=1)
        draw.text((right+43,row),txt,font=bold,fill=col,anchor="lm")
    for yy in range(top,bottom,14):draw.line((sx,yy,sx,min(yy+7,bottom)),fill=gold,width=2)
    draw.text((sx,bottom+46),("Stop " if stop else "Signal ")+stamp.strftime("%H:%M"),font=bold,fill=gold,anchor="mt")
    dts=stamp.strftime("%d.%m.%Y %H:%M:%S")
    summary=f"Signal: {dts} MSK  |  Log2 price scale"
    summary+=f"  |  Planned spot R: {ratios[0]:.2f} / {ratios[1]:.2f} / {ratios[2]:.2f}"
    if stop:
        hit = stop["exit_price"]
        draw.ellipse((sx-7,y(hit)-7,sx+7,y(hit)+7),fill=red,outline=fg,width=2)
        summary=f"STOP observed {dts} MSK  |  Exit {fp(hit)}  |  {stop['pnl']:+.2f}R"
    draw.text((32,929),summary,font=sub,fill=fg)
    footer=("Futures SL (bot): "+format_price(sig.asset, fut)+" • separate price basis; not plotted on source chart" if fut is not None
            else "No separate futures stop published by bot.")
    draw.text((32,966),footer,font=normal,fill=faint)
    out=io.BytesIO(); im.save(out,format="PNG");return out.getvalue()
