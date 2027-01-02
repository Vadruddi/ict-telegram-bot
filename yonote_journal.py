"""Opt-in, independent journal export. No Telegram or trading operations."""
from __future__ import annotations

import datetime as dt
import json
import os
import queue
import threading
import time
from urllib.parse import urlparse, parse_qs
import re
import requests

_queue=queue.Queue(maxsize=8)
_worker_lock=threading.Lock()
_worker=None

ROOT_TITLE="OpenWawes"
SIGNAL_TF_ORDER=("D1","H4","H1","288m","M15","M5")


def normalize_tf(value):
    raw=str(value or "").strip()
    if not raw:
        return ""
    token=raw.split()[0]
    up=token.upper().replace("М","M")
    if up in ("D1","H4","H1","M15","M5"):
        return up
    if up in ("288","288M"):
        return "288m"
    return token


def signal_tf(sig):
    return normalize_tf(getattr(sig,"entry_timeframe",""))


def tf_section_title(tf):
    return f"Статистика {tf}"


def _tf_parents_from_env():
    raw=os.getenv("YONOTE_TF_PARENTS","").strip()
    if not raw:
        return {}
    try:
        data=json.loads(raw)
    except ValueError as exc:
        raise ValueError("Invalid YONOTE_TF_PARENTS") from exc
    if not isinstance(data,dict):
        raise ValueError("Invalid YONOTE_TF_PARENTS")
    out={}
    for key,value in data.items():
        tf=normalize_tf(key)
        if tf not in SIGNAL_TF_ORDER:
            continue
        if not isinstance(value,str) or not value.strip():
            raise ValueError("Invalid YONOTE_TF_PARENTS")
        out[tf]=value.strip()
    return out


def unpack_cfg(cfg):
    if len(cfg)==5:
        token,base,root,parent,hosts=cfg
        tf_parents={}
    else:
        token,base,root,parent,hosts,tf_parents=cfg
        tf_parents=dict(tf_parents or {})
    return token,base,root,parent,hosts,tf_parents


def _cfg():
    if os.getenv("VAHATRADE_JOURNAL_ENABLED","").strip()!="1":
        return None
    token=os.getenv("YONOTE_API_TOKEN","").strip()
    base=os.getenv("YONOTE_BASE_URL","").strip().rstrip("/")
    root=os.getenv("YONOTE_ROOT_ID","").strip()
    parent=os.getenv("YONOTE_PARENT_ID","").strip()
    hosts={s.strip().lower() for s in os.getenv("YONOTE_UPLOAD_HOSTS","").split(",") if s.strip()}
    p=urlparse(base)
    if (not token or not root or not parent or not hosts or p.scheme!="https" or not p.hostname
            or p.username or p.password or p.query or p.fragment or p.path or p.port):
        raise ValueError("Missing or invalid journal configuration")
    return token,base,root,parent,hosts,_tf_parents_from_env()


def _transient(exc):
    return isinstance(exc, (requests.ConnectionError, requests.Timeout)) and not isinstance(exc, requests.exceptions.SSLError)


def _retry_network(operation, stage):
    for attempt in range(4):
        try:
            return operation()
        except requests.RequestException as exc:
            if not _transient(exc) or attempt == 3:
                raise
            print(f"[VahaTrade] {stage}: {type(exc).__name__}; retry {attempt+1}/3", flush=True)
            time.sleep(2 ** attempt)


class YonoteAPI:
    def __init__(self, token,base):
        self.token=token
        self.base=base

    def call(self, endpoint,payload):
        # No delete/move/share or trading endpoint exists in this module.
        if endpoint not in {"documents.info","documents.list","documents.create",
                            "attachments.create","documents.update"}:
            raise ValueError("Unsupported journal operation")
        import requests
        timeout=(5,45) if endpoint=="documents.create" else (5,25)
        r=requests.post(self.base+"/api/"+endpoint,json=payload,
            headers={"Authorization":"Bearer "+self.token,"Accept":"application/json"},
            timeout=timeout,allow_redirects=False)
        if not 200<=r.status_code<300:
            raise RuntimeError(f"Yonote {endpoint} HTTP {r.status_code}")
        result=r.json()
        if result.get("ok") is False or result.get("success") is False or "data" not in result:
            raise RuntimeError(f"Yonote {endpoint} unsuccessful")
        return result

    def markdown(self, doc):
        # Read actual Markdown, not documents.info's plain-text projection.
        import uuid
        doc = str(uuid.UUID(str(doc)))
        r = requests.get(self.base+"/api/v2/documents/"+doc+"/markdown",
            headers={"Authorization":"Bearer "+self.token,"Accept":"application/json"},
            timeout=(5,25),allow_redirects=False)
        if r.status_code != 200:
            raise RuntimeError(f"Yonote markdown HTTP {r.status_code}")
        data = r.json().get("data")
        if not isinstance(data,str):
            raise RuntimeError("Invalid Yonote markdown")
        return data


def signal_title(method,sig):
    if method not in ("ICT","NEoWave"): raise ValueError("Invalid method")
    if sig.direction not in (-1,1): raise ValueError("Invalid direction")
    asset=str(getattr(sig,"asset","") or "")
    symbol=asset[:-4] + "-USDT" if asset.endswith("USDT") and len(asset) > 4 else None
    if symbol is None and asset.endswith("USDT") and len(asset)>4:
        symbol=f"{asset[:-4]}-USDT"
    if symbol is None: raise ValueError("Unknown asset")
    when=dt.datetime.fromtimestamp(sig.created_ts,dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    return f"{method} · {symbol} · {'Long' if sig.direction==1 else 'Short'} · {when}"


def verify_scope(api,parent,root,expected_title=None):
    p=api.call("documents.info",{"id":parent})["data"]
    if p.get("id")!=parent or p.get("parentDocumentId")!=root or not p.get("collectionId"):
        raise ValueError("Parent not within configured journal")
    if expected_title is not None and p.get("title")!=expected_title:
        raise ValueError("Parent section mismatch")
    r=api.call("documents.info",{"id":root})["data"]
    if (r.get("id")!=root or r.get("title")!=ROOT_TITLE or r.get("parentDocumentId") is not None
            or r.get("collectionId")!=p.get("collectionId")):
        raise ValueError("Wrong journal root")
    return p["collectionId"]


def find_existing(api,parent,title):
    offset=0
    for _ in range(100):
        page=api.call("documents.list",{"parentDocumentId":parent,"limit":25,"offset":offset})["data"]
        if not isinstance(page,list): raise RuntimeError("Unexpected document list")
        for d in page:
            if d.get("title")==title:
                return d["id"]
        if not page or len(page)<25: return None
        offset+=len(page)
    raise RuntimeError("Cannot verify duplicates")


def resolve_tf_parent(api,tf,root,default_parent,tf_parents,*,create_missing=True):
    """Return (parent_id, expected_title) for the timeframe section of a signal."""
    if tf in SIGNAL_TF_ORDER:
        title=tf_section_title(tf)
        pid=(tf_parents or {}).get(tf)
        if pid:
            return pid,title
        existing=find_existing(api,root,title)
        if existing:
            return existing,title
        if not create_missing:
            raise ValueError("TF section not configured")
        info=api.call("documents.info",{"id":root})["data"]
        collection=info.get("collectionId")
        if not collection or info.get("title")!=ROOT_TITLE or info.get("parentDocumentId") is not None:
            raise ValueError("Wrong journal root")
        doc=api.call("documents.create",{"title":title,"text":"","collectionId":collection,
                                         "parentDocumentId":root,"publish":True})["data"]
        if doc.get("parentDocumentId")!=root or doc.get("collectionId")!=collection or not doc.get("id"):
            raise ValueError("Created TF section outside journal")
        return doc["id"],title
    return default_parent,None


def upload_png(api,doc,name,png,hosts):
    import requests
    a=_retry_network(lambda: api.call("attachments.create",{"name":name,"documentId":doc,
             "contentType":"image/png","size":len(png)}), "attachment metadata")["data"]
    url=a["uploadUrl"]
    p=urlparse(url)
    if p.scheme!="https" or p.hostname not in hosts or p.username or p.password or p.port not in (None,443):
        raise ValueError("Unapproved upload host; inspect the signed storage origin locally")
    # Presigned side receives only PNG and provider's form fields; never Yonote API token.
    # Retry the same signed object/form, not another attachment.
    r=_retry_network(lambda: requests.post(url,data=a["form"],files={"file":(name,png,"image/png")},
         timeout=(5,35),allow_redirects=False), "PNG upload")
    if not 200<=r.status_code<300: raise RuntimeError(f"PNG upload HTTP {r.status_code}")
    attachment=a["attachment"]
    aid=attachment.get("id")
    if not aid: raise RuntimeError("Yonote did not return attachment ID")
    import uuid
    aid=str(uuid.UUID(str(aid)))
    # Confirm the uploaded file via the documented attachment redirect endpoint.
    import hashlib
    redirect=_retry_network(lambda: requests.post(api.base+"/api/attachments.redirect",json={"id":aid,"documentId":doc},
        headers={"Authorization":"Bearer "+api.token},timeout=(5,25),allow_redirects=False), "attachment redirect")
    if redirect.status_code!=302: raise RuntimeError("Attachment redirect failed")
    location=redirect.headers["Location"]; parsed=urlparse(location)
    if parsed.scheme!="https" or parsed.hostname not in hosts or parsed.username or parsed.password or parsed.port not in (None,443):
        raise ValueError("Unapproved download host")
    for attempt in range(4):
        try:
            downloaded=requests.get(location,timeout=(5,35),allow_redirects=False)
            if downloaded.status_code not in (404, 429, 500, 502, 503, 504): break
        except requests.RequestException as exc:
            if not _transient(exc) or attempt == 3: raise
            print(f"[VahaTrade] PNG readback: {type(exc).__name__}; retry {attempt+1}/3", flush=True)
        if attempt < 3: time.sleep(2 ** attempt)
    if downloaded.status_code!=200 or hashlib.sha256(downloaded.content).digest()!=hashlib.sha256(png).digest():
        raise RuntimeError("Uploaded PNG verification failed")
    # Prefer Yonote's own stable reference. Do not embed a signed storage URL.
    ref=attachment.get("url","")
    if ref.startswith("/api/attachments.redirect?"):
        return api.base+ref
    if ref.startswith(api.base+"/api/attachments.redirect?"):
        return ref
    return api.base+"/api/attachments.redirect?id="+aid


def _markdown(value):
    # Escape markup from labels/notes; preserve contents and do not generate HTML.
    s=str(value if value is not None else "—")
    return s.replace("\\","\\\\").replace("<","&lt;").replace(">","&gt;").replace("|","\\|").replace("[","\\[").replace("]","\\]")


def _fmt_basis(value):
    try:
        v=float(value)
    except (TypeError,ValueError):
        return _markdown(value)
    if not v:
        return "0"
    s=f"{v:.8f}".rstrip("0").rstrip(".")
    return "0" if s in ("","-0") else s


def signal_body(method,sig,analysis):
    from journal_charts import signal_levels,target_rr,format_price,MSK
    levels=signal_levels(sig)
    rr=target_rr(levels)
    stamp=dt.datetime.fromtimestamp(sig.created_ts,MSK).strftime("%d.%m.%Y %H:%M:%S MSK")
    setup=getattr(sig,"model_name_ru",getattr(sig,"setup_title_ru",""))
    source=analysis.data.source_label
    lines=[f"**{method} · {sig.asset} · {'LONG' if sig.direction==1 else 'SHORT'}**",
           f"Время сигнала: {stamp}", f"ID бота: `{sig.signal_id}`",
           "Статус: сигнал, исполнение не подтверждено.",
           f"Источник анализа: {_markdown(source)}",
           "", "| Уровень (источник анализа / спот) | Цена | R |","| --- | ---: | ---: |"]
    for k,label,r in (("entry","Entry","—"),("sl","Stop Loss","−1"),("tp1","TP1",f"{rr[0]:.2f}"),
                     ("tp2","TP2",f"{rr[1]:.2f}"),("tp3","TP3",f"{rr[2]:.2f}")):
        lines.append(f"| {label} | {format_price(sig.asset,levels[k])} | {r} |")
    fut=getattr(sig,"futures_stop_loss",None)
    if fut is not None:
        ftps=[getattr(sig,k,None) for k in ("futures_tp1","futures_tp2","futures_tp3")]
        if all(v is not None for v in ftps):
            tp_txt=f"TP1 {format_price(sig.asset,ftps[0])} · TP2 {format_price(sig.asset,ftps[1])} · TP3 {format_price(sig.asset,ftps[2])}"
        else:
            tp_txt="TP — спотовые"
        lines.append(f"\n**Фьючерсные уровни из сигнала:** SL {format_price(sig.asset,fut)} · {tp_txt} ({_markdown(sig.futures_source_label)}); базис {_fmt_basis(sig.futures_basis)}. В таблице — спотовые уровни источника анализа; фьючерсные сдвинуты на базис.")
    lines.extend(["", f"R:R по боту: {sig.rr_ratio}:1. Значения R в таблице рассчитаны по спотовым уровням.",
                  f"Риск по боту: ${sig.risk_usd}; объём: {_markdown(sig.position_size_label)}.",
                  f"Оценка: {sig.confidence_score}/100", f"Стратегия: {_markdown(setup)}",
                  "", "## Логика сигнала"])
    lines.extend("- "+_markdown(r) for r in sig.reasons_ru)
    lines.extend("- "+_markdown(r) for r in getattr(sig,"wave_confirmations",[]))
    if normalize_tf(getattr(sig,"entry_timeframe",""))=="D1":
        charts_note="Только D1 (оригинальный график бота) и H4; графики исполнения фьючерса не подменяют спот."
    else:
        charts_note="Только таймфрейм сигнала и младшие ТФ; графики исполнения фьючерса не подменяют спот."
    lines.extend(["", "## Графики на момент сигнала", charts_note])
    return "\n\n".join(lines[:6])+"\n"+"\n".join(lines[6:])

def _create_card(api, parent, name, body, collection, *, attempts=4):
    """POST documents.create; on a timeout re-check the title before retrying.

    YouNote sometimes commits a create but times out the response. Retrying blind
    would duplicate the card, so each retry first looks for the card by title.
    """
    payload={"title":name,"text":body,"collectionId":collection,
             "parentDocumentId":parent,"publish":True}
    for attempt in range(attempts):
        try:
            return api.call("documents.create",payload)["data"]
        except requests.RequestException as exc:
            if not _transient(exc) or attempt==attempts-1:
                raise
            print(f"[VahaTrade] card create: {type(exc).__name__}; retry {attempt+1}/{attempts-1}",flush=True)
            time.sleep(2**attempt*2)
            found=_retry_network(lambda: find_existing(api,parent,name),"duplicate check")
            if found:
                return api.call("documents.info",{"id":found})["data"]


def _append_links(api, docid, links):
    # Retry a lost response only after checking the actual persisted image IDs.
    # A successful append may have happened even if the request raised ConnectionError.
    pending = list(links)
    for attempt in range(4):
        try:
            api.call("documents.update",{"id":docid,"text":"\n\n".join(block for _,block in pending),"append":True})
            return
        except requests.RequestException as exc:
            if not _transient(exc):
                raise
            time.sleep(2 ** attempt)
            md = _retry_network(lambda: api.markdown(docid), "append verification")
            attached = {m.lower() for m in re.findall(
                r"!\[[^\]]*\]\([^)]*?attachments\.redirect\?id=([0-9a-f-]{36})",md,re.I)}
            pending = [(url,block) for url,block in pending
                       if parse_qs(urlparse(url).query).get("id",[""])[0].lower() not in attached]
            if not pending:
                return
            if attempt == 3:
                raise
            print(f"[VahaTrade] image links: {type(exc).__name__}; retry {attempt+1}/3",flush=True)


def publish_signal(method,sig,analysis,cfg,*,original_png=None,on_doc=None):
    from journal_charts import capture_frames,render_chart,frames_for_signal,normalize_signal_tf
    token,base,root,parent,hosts,tf_parents=unpack_cfg(cfg)
    api=YonoteAPI(token,base)
    tf=signal_tf(sig)
    parent,expected_title=resolve_tf_parent(api,tf,root,parent,tf_parents)
    collection=verify_scope(api,parent,root,expected_title=expected_title)
    name=signal_title(method,sig)
    if find_existing(api,parent,name):
        return "duplicate (no writes)"
    # Generate all source charts before creating a document, reducing partial writes.
    # Только ТФ сигнала и младше; ТФ сигнала уже есть в оригинальном PNG бота.
    sig_tf=normalize_signal_tf(getattr(sig,"entry_timeframe",""))
    images=[("Original-bot",original_png)] if original_png is not None else []
    for f in capture_frames(analysis,sig):
        if original_png is not None and f.name==sig_tf:
            continue
        if not f.bars: continue
        try:
            images.append((f.name,render_chart(f,sig,method,analysis.data.source_label)))
        except (ValueError,TypeError,ArithmeticError):
            continue
    body=signal_body(method,sig,analysis)
    if original_png is None: body+="\n\nИсходный PNG бота недоступен."
    wanted=frames_for_signal(sig)
    if original_png is not None:
        wanted=[f for f in wanted if f!=sig_tf]
    missing=[f for f in wanted if f not in {n for n,_ in images}]
    if missing: body+="\n\nНедостаточно исходных свечей: "+", ".join(missing)
    # Recheck after rendering, to reduce collisions with manually submitted MCP cards.
    if find_existing(api,parent,name):
        return "duplicate (no writes)"
    doc=_create_card(api,parent,name,body,collection)
    docid=doc["id"]
    if doc.get("parentDocumentId")!=parent or doc.get("collectionId")!=collection:
        raise ValueError("Created document outside expected scope; stopped")
    if on_doc is not None:
        try:
            on_doc(doc)
        except Exception as exc:
            print(f"[VahaTrade] card callback skipped ({type(exc).__name__})",flush=True)
    links=[]
    failed=[]
    try:
        for frame,png in images:
            try:
                url=upload_png(api,docid,f"VahaTrade-{frame}.png",png,hosts)
            except requests.RequestException as exc:
                if not _transient(exc):
                    raise
                failed.append(frame)
                print(f"[VahaTrade] {frame}: upload pending after connection retries ({type(exc).__name__})",flush=True)
                continue
            heading="Оригинальный график бота (Telegram)" if frame=="Original-bot" else frame
            links.append((url,f"### {heading}\n\n![{frame}]({url})"))
    finally:
        if links:
            # Append verified successes even if another frame failed; never overwrite existing content.
            _append_links(api,docid,links)
    detail=f"; not delivered: {', '.join(failed)}" if failed else ""
    return f"created, {len(links)} charts"+detail


_retry_attempts={}
_RETRY_DELAYS=(10,20,30,60,60,120,120,180,180,300,300)


def _schedule_retry(item, key):
    attempt=_retry_attempts.get(key,0)+1
    if attempt>len(_RETRY_DELAYS):
        _retry_attempts.pop(key,None)
        print("[VahaTrade] Journal delivery gave up after retries; card is missing.",flush=True)
        return
    _retry_attempts[key]=attempt
    delay=_RETRY_DELAYS[attempt-1]
    def _again():
        try:
            _queue.put_nowait(item)
        except queue.Full:
            _schedule_retry(item,key)
    t=threading.Timer(delay,_again)
    t.daemon=True
    t.start()


def _run():
    while True:
        item=_queue.get()
        method,sig,analysis,cfg,original_png=item
        try:
            def _remember(doc):
                try:
                    import journal_boards
                    journal_boards.on_card_created(sig.signal_id, cfg[1], doc)
                except Exception:
                    pass
            print("[VahaTrade] "+publish_signal(method,sig,analysis,cfg,original_png=original_png,on_doc=_remember),flush=True)
            _retry_attempts.pop(getattr(sig,"signal_id","") or getattr(sig,"setup_key",""),None)
        except Exception as exc:
            # Do not log request URLs, body, keys, or signed form credentials.
            key=getattr(sig,"signal_id","") or getattr(sig,"setup_key","")
            if _transient(exc):
                print(f"[VahaTrade] Journal delivery failed ({type(exc).__name__}); retry scheduled.",flush=True)
                _schedule_retry(item,key)
            else:
                print(f"[VahaTrade] Journal delivery failed ({type(exc).__name__}); check the card before retry.",flush=True)
        finally:
            _queue.task_done()


def enqueue_signal(method,sig,analysis,original_path=None):
    """Call only from an already-registered fresh signal branch; never blocks scanner."""
    global _worker
    try:
        cfg=_cfg()
        if cfg is None: return
        with _worker_lock:
            if _worker is None or not _worker.is_alive():
                _worker=threading.Thread(target=_run,name="vahatrade-journal",daemon=True)
                _worker.start()
        import copy
        # The existing bot already rendered this exact PNG for Telegram. Copy bytes
        # immediately so a later chart with the same filename cannot replace it.
        original_png=None
        if original_path is not None:
            try:
                from pathlib import Path
                p=Path(original_path)
                if p.stat().st_size<=8*1024*1024:
                    data=p.read_bytes()
                    if data.startswith(b"\x89PNG\r\n\x1a\n"): original_png=data
            except OSError:
                pass
        _queue.put_nowait((method,copy.deepcopy(sig),copy.deepcopy(analysis),cfg,original_png))
    except Exception as exc:
        # Journaling is best-effort; it must not prevent Telegram or market scanning.
        print(f"[VahaTrade] Journal enqueue skipped ({type(exc).__name__})",flush=True)
