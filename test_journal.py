import os
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace as N
from io import BytesIO
from PIL import Image
import journal_charts as ch
import yonote_journal as yj

def bars(n=150, period=60, end=1800000000):
    return [N(timestamp=end-(n-i)*period,open=100+i*.02,high=101+i*.02,low=99+i*.02,close=100.5+i*.02,volume=1) for i in range(n)]

def sig(direction=1):
    return N(asset='BTCUSDT',signal_id='BTCUSDT_L_1800000001',direction=direction,
             created_ts=1800000001.,entry_price=103,stop_loss=101 if direction==1 else 105,
             tp1=105 if direction==1 else 101,tp2=107 if direction==1 else 99,
             tp3=109 if direction==1 else 97, futures_stop_loss=102 if direction==1 else 106,
             futures_tp1=106 if direction==1 else 102, futures_tp2=108 if direction==1 else 100,
             futures_tp3=110 if direction==1 else 98,
             futures_basis=1.,futures_source_label='BingX',rr_ratio=3,confidence_score=67,
             risk_usd=30,position_size_label='test',reasons_ru=['test'],setup_title_ru='demo')

class ChartTests(unittest.TestCase):
    def test_levels_use_spot_and_independent_rr_for_both_sides(self):
        for d in (1,-1):
            levels=ch.signal_levels(sig(d))
            self.assertEqual(levels['sl'], 101 if d==1 else 105)
            self.assertEqual(ch.target_rr(levels), (1.,2.,3.))
    def test_m3_excludes_incomplete_buckets_and_future_bars(self):
        b=bars(10,60,1800000000)
        out=ch.aggregate_m3(b,1800000000)
        self.assertTrue(out)
        self.assertTrue(all(x.timestamp%180==0 and x.timestamp+180<=1800000000 for x in out))
    def test_labels_are_exact_report_text_and_coordinates(self):
        w=N(points=[N(time_unit=13,timestamp=1799999900)],monowaves=[])
        report=N(primary_pattern=N(labels=[(13,100.,'NEo :F3'),(99,123,'Not mapped')]))
        _,labels=ch.wave_overlay(w,report,1800000001)
        self.assertEqual(labels,[(1799999900,100.,'NEo :F3')])
    def test_structural_levels_from_report(self):
        p=N(invalidation_price=98.5,projected_target=108.25)
        self.assertEqual(ch.structural_levels(N(primary_pattern=p)),[(98.5,"Pattern invalidation"),(108.25,"Pattern target")])
        self.assertEqual(ch.structural_levels(N(primary_pattern=None)),[])
    def test_real_render_png(self):
        frame=ch.Frame('M15',900,bars(120,900),[],[],[],[],'No native pattern')
        png=ch.render_chart(frame,sig(),'NEoWave','Spot sample')
        im=Image.open(BytesIO(png)); self.assertEqual(im.size,(1800,1020)); self.assertEqual(im.format,'PNG')
    def test_native_reports_are_used_not_new_pattern_analysis(self):
        point=N(time_unit=1,timestamp=1799999900,price=100)
        chart=N(points=[point],monowaves=[])
        report=N(primary_pattern=N(labels=[(1,100,'custom label')]))
        data=N(asset='BTCUSDT',source_label='test',bars_d1=bars(150,86400),bars_288m=bars(150,17280),bars_h1=bars(150,3600),bars_m15=bars(150,900),bars_m5=bars(150,300),bars_m1=bars(450))
        a=N(data=data,chart_d1=chart,chart_288m=chart,chart_h1=chart,chart_m15=chart,neo_d1=report,neo_288m=report,neo_h1=report,neo_m15=report)
        frames=ch.capture_frames(a,sig())
        self.assertEqual([f.name for f in frames],list(ch.FRAMES))
        self.assertEqual(frames[0].labels,[(1799999900,100.,'custom label')])
        self.assertFalse(frames[-1].labels)
    def test_frames_only_signal_tf_and_lower(self):
        s=sig()
        cases={
            "M5 (закрытая свеча)": ["M5"],
            "M15 (закрытая свеча)": ["M15","M5"],
            "H1 (закрытая свеча)": ["H1","M15","M5"],
            "H4 (закрытая свеча)": ["H4","H1","M15","M5"],
            "288m (закрытая свеча)": ["288m","H4","H1","M15","M5"],
            "D1 (закрытая свеча)": ["H4"],
        }
        for tf, expected in cases.items():
            s.entry_timeframe=tf
            self.assertEqual(ch.frames_for_signal(s), expected, tf)
    def test_m5_signal_uses_native_wave_report(self):
        point=N(time_unit=1,timestamp=1799999900,price=100)
        chart=N(points=[point],monowaves=[])
        report=N(primary_pattern=N(name_ru="Трендовый Импульс",labels=[(1,100,":5")]))
        data=N(asset="SUIUSDT",source_label="test",bars_m5=bars(30,300),bars_m1=[])
        s=sig(); s.asset="SUIUSDT"; s.entry_timeframe="M5 (закрытая свеча, подтверждение Нили)"
        frames=ch.capture_frames(N(data=data,neo_m5=report,chart_m5=chart),s)
        self.assertEqual([f.name for f in frames],["M5"])
        self.assertEqual(frames[0].labels,[(1799999900,100.,":5")])
        self.assertEqual(frames[0].note,"Трендовый Импульс")
    def test_price_format_uses_asset_precision(self):
        self.assertEqual(ch.format_price("BANKUSDT",0.0172),"0.01720")
        self.assertEqual(ch.format_price("SUIUSDT",0.5493),"0.54930")
        self.assertEqual(ch.format_price("ALGOUSDT",0.1118),"0.11180")
        self.assertEqual(ch.format_price("BTCUSDT",103.0),"103.0")
        self.assertEqual(ch.format_price("ETHUSDT",1572.13),"1572.13")
        self.assertEqual(ch.format_price("HOMEUSDT",0.0165),"0.01650")
    def test_capture_frames_m5_signal_has_only_m5(self):
        data=N(asset='BTCUSDT',source_label='test',bars_m5=bars(30,300),bars_m15=[],bars_h1=[],
               bars_h4=[],bars_288m=[],bars_m1=[])
        s=sig(); s.entry_timeframe="M5 (закрытая свеча, подтверждение Нили)"
        frames=ch.capture_frames(N(data=data),s)
        self.assertEqual([f.name for f in frames],["M5"])
        s.entry_timeframe="H1 (закрытая свеча)"
        frames=ch.capture_frames(N(data=data),s)
        self.assertEqual([f.name for f in frames],["H1","M15","M5"])
    def test_capture_frames_d1_signal_has_only_h4(self):
        data=N(asset='BTCUSDT',source_label='test',bars_d1=bars(30,86400),
               bars_h4=bars(40,14400),bars_h1=bars(40,3600),bars_m15=bars(40,900),
               bars_m5=bars(40,300),bars_288m=bars(40,17280),bars_m1=[])
        s=sig(); s.entry_timeframe="D1 (закрытая свеча, подтверждение Нили)"
        frames=ch.capture_frames(N(data=data),s)
        self.assertEqual([f.name for f in frames],["H4"])
    def test_ict_coordinate_mapping_uses_original_builder(self):
        from wave_chart import build_wave_chart
        data=N(asset="BTCUSDT",source_label="fixture",bars_d1=bars(80,86400),
               bars_288m=bars(90,17280),bars_h1=bars(100,3600),bars_m15=bars(120,900),
               bars_m5=bars(150,300),bars_m1=bars(450))
        original=build_wave_chart(data.bars_m15,"M15",900,sub_bars=data.bars_m1,target_monowaves=44)
        point=next(p for p in original.points if p.timestamp<=sig().created_ts)
        report=N(primary_pattern=N(labels=[(point.time_unit,point.price,":F3")]))
        frames=ch.capture_frames(N(data=data,neo_m15=report),sig())
        self.assertIn((point.timestamp,point.price,":F3"),next(f for f in frames if f.name == "M15").labels)
class JournalTests(unittest.TestCase):
    def test_no_network_without_opt_in(self):
        with patch.dict(os.environ,{},clear=True),patch.object(yj,'_queue') as q:
            yj.enqueue_signal('ICT',sig(),N())
            q.put_nowait.assert_not_called()
    def test_duplicate_title_matches_mcp(self):
        self.assertEqual(yj.signal_title('ICT',sig()),'ICT · BTC-USDT · Long · 2027-01-15T08:00Z')
    def test_reject_wrong_parent_before_any_write(self):
        api=Mock(); api.call.side_effect=[{'data':{'id':'p','title':'ICT','parentDocumentId':'wrong','collectionId':'c'}}]
        with self.assertRaises(ValueError): yj.verify_scope(api,'p','r')
        self.assertEqual(api.call.call_count,1)
    def test_reject_wrong_timeframe_section(self):
        api=Mock(); api.call.side_effect=[{'data':{'id':'p','title':'Статистика M5','parentDocumentId':'r','collectionId':'c'}}]
        with self.assertRaises(ValueError): yj.verify_scope(api,'p','r',expected_title='Статистика D1')
        self.assertEqual(api.call.call_count,1)
    def test_uni_signal_title_supported(self):
        s=sig(); s.asset='UNIUSDT'
        self.assertEqual(yj.signal_title('ICT',s),'ICT · UNI-USDT · Long · 2027-01-15T08:00Z')
    def test_signal_body_lists_futures_tp_levels(self):
        body=yj.signal_body('ICT',sig(1),N(data=N(source_label='spot')))
        self.assertIn("SL 102.0 · TP1 106.0 · TP2 108.0 · TP3 110.0",body)
        old=sig(1); del old.futures_tp1
        legacy=yj.signal_body('ICT',old,N(data=N(source_label='spot')))
        self.assertIn("TP — спотовые",legacy)
    def test_signal_body_keeps_precision_of_cheap_assets_and_basis(self):
        s=sig(-1)
        s.asset='BANKUSDT'; s.entry_price=0.0172; s.stop_loss=0.0178
        s.tp1=0.0166; s.tp2=0.0160; s.tp3=0.0154
        s.futures_stop_loss=0.0178; s.futures_tp1=0.0166; s.futures_tp2=0.0160; s.futures_tp3=0.0154
        s.futures_basis=-4e-06
        body=yj.signal_body('ICT',s,N(data=N(source_label='spot')))
        self.assertIn("| Entry | 0.01720 | — |",body)
        self.assertIn("| Stop Loss | 0.01780 | −1 |",body)
        self.assertIn("| TP1 | 0.01660 | 1.00 |",body)
        self.assertIn("SL 0.01780 · TP1 0.01660 · TP2 0.01600 · TP3 0.01540",body)
        self.assertIn("базис -0.000004",body)
        self.assertNotIn("0.02",body)
        self.assertNotIn("e-0",body)
    def test_signal_body_has_no_false_m5_note(self):
        s=sig(1); s.entry_timeframe="H1 (закрытая свеча, подтверждение Нили)"
        body=yj.signal_body('ICT',s,N(data=N(source_label='spot')))
        self.assertNotIn("нет исходной волновой разметки",body)
    def test_missing_tf_section_is_created_under_root(self):
        api=Mock(); api.call.side_effect=[{'data':[]},
            {'data':{'id':'r','title':'OpenWawes','parentDocumentId':None,'collectionId':'c'}},
            {'data':{'id':'sec_d1','title':'Статистика D1','parentDocumentId':'r','collectionId':'c'}}]
        pid,title=yj.resolve_tf_parent(api,'D1','r','p_card',{},create_missing=True)
        self.assertEqual((pid,title),('sec_d1','Статистика D1'))
        self.assertEqual(api.call.call_args_list[2].args[0],'documents.create')
        self.assertEqual(api.call.call_args_list[2].args[1]['parentDocumentId'],'r')
    def test_duplicate_prevents_create(self):
        api=Mock(); api.call.side_effect=[{'data':[{'id':'existing','title':yj.signal_title('ICT',sig())}]}]
        self.assertEqual(yj.find_existing(api,'p',yj.signal_title('ICT',sig())),'existing')
        self.assertEqual(api.call.call_args.args[0],'documents.list')
    def test_upload_blocks_untrusted_hosts(self):
        api=Mock(); api.call.return_value={'data':{'uploadUrl':'https://example.net/upload','form':{},'attachment':{'id':'abc'}}}
        with patch('requests.post') as post:
            with self.assertRaises(ValueError): yj.upload_png(api,'doc','test.png',b'x',{'allowed.example'})
            post.assert_not_called()

    def test_successful_upload_verifies_bytes(self):
        aid="497f6eca-6276-4993-bfeb-53cbbbba6f08"
        api=Mock(); api.base="https://yonote.example"; api.token="secret"
        api.call.return_value={"data":{"uploadUrl":"https://storage.example/upload","form":{"key":"png"},
            "attachment":{"id":aid,"url":"/api/attachments.redirect?id="+aid}}}
        upload=Mock(status_code=204)
        redirect=Mock(status_code=302,headers={"Location":"https://storage.example/download"})
        download=Mock(status_code=200,content=b"png")
        with patch("requests.post",side_effect=[upload,redirect]) as post,patch("requests.get",return_value=download):
            url=yj.upload_png(api,"doc","test.png",b"png",{"storage.example"})
        self.assertEqual(url,"https://yonote.example/api/attachments.redirect?id="+aid)
        self.assertNotIn("headers",post.call_args_list[0].kwargs)
    def test_original_png_first_and_same_bytes(self):
        raw=b"original-bot-png"
        d=N(source_label="spot"); api=Mock()
        api.call.side_effect=[{"data":{"id":"p","title":"ICT","parentDocumentId":"r","collectionId":"c"}},
            {"data":{"id":"r","title":"OpenWawes","parentDocumentId":None,"collectionId":"c"}},
            {"data":[]},{"data":[]},{"data":{"id":"new","parentDocumentId":"p","collectionId":"c"}},{"data":{}}]
        f=ch.Frame("M15",900,bars(20,900),[],[],[],[],"demo")
        with patch.object(yj,"YonoteAPI",return_value=api),patch.object(ch,"capture_frames",return_value=[f]),\
             patch.object(ch,"render_chart",return_value=b"new-render"),patch.object(yj,"upload_png",return_value="https://example/image") as upload:
            result=yj.publish_signal("ICT",sig(),N(data=d),("token","base","r","p",{"storage"}),original_png=raw)
        self.assertEqual(result,"created, 2 charts")
        self.assertEqual(upload.call_args_list[0].args[3],raw)
        self.assertEqual(upload.call_args_list[1].args[3],b"new-render")
        self.assertLess(api.call.call_args_list[-1].args[1]["text"].find("Original"),api.call.call_args_list[-1].args[1]["text"].find("M15"))
    def test_create_and_attach_use_selected_parent(self):
        d=N(source_label="spot")
        sig0=sig()
        api=Mock(); api.call.side_effect=[{"data":{"id":"p","title":"ICT","parentDocumentId":"r","collectionId":"c"}},
            {"data":{"id":"r","title":"OpenWawes","parentDocumentId":None,"collectionId":"c"}},
            {"data":[]},{"data":[]},{"data":{"id":"new","parentDocumentId":"p","collectionId":"c"}},{"data":{}}]
        f=ch.Frame("M15",900,bars(20,900),[],[],[],[],"demo")
        with patch.object(yj,"YonoteAPI",return_value=api),patch.object(ch,"capture_frames",return_value=[f]),\
             patch.object(ch,"render_chart",return_value=b"png"),patch.object(yj,"upload_png",return_value="https://example/image"):
            self.assertEqual(yj.publish_signal("ICT",sig0,N(data=d),("token","base","r","p",{"storage"})),"created, 1 charts")
        endpoints=[c.args[0] for c in api.call.call_args_list]
        self.assertEqual(endpoints,["documents.info","documents.info","documents.list","documents.list","documents.create","documents.update"])
        self.assertEqual(api.call.call_args_list[4].args[1]["parentDocumentId"],"p")
        self.assertTrue(api.call.call_args_list[5].args[1]["append"])
    def test_create_timeout_reuses_card_committed_by_yonote(self):
        import requests
        d=N(source_label="spot"); s=sig(); title=yj.signal_title("ICT",s)
        api=Mock(); api.call.side_effect=[
            {"data":{"id":"p","title":"ICT","parentDocumentId":"r","collectionId":"c"}},
            {"data":{"id":"r","title":"OpenWawes","parentDocumentId":None,"collectionId":"c"}},
            {"data":[]},{"data":[]},
            requests.Timeout("read timed out"),
            {"data":[{"id":"new","title":title}]},
            {"data":{"id":"new","parentDocumentId":"p","collectionId":"c"}},
            {"data":{}}]
        f=ch.Frame("M15",900,bars(20,900),[],[],[],[],"demo")
        with patch.object(yj,"YonoteAPI",return_value=api),patch.object(yj.time,"sleep"),\
             patch.object(ch,"capture_frames",return_value=[f]),patch.object(ch,"render_chart",return_value=b"png"),\
             patch.object(yj,"upload_png",return_value="https://example/image") as upload:
            result=yj.publish_signal("ICT",s,N(data=d),("token","base","r","p",{"storage"}))
        self.assertEqual(result,"created, 1 charts")
        self.assertEqual(upload.call_count,1)
        create_calls=[c for c in api.call.call_args_list if c.args[0]=="documents.create"]
        self.assertEqual(len(create_calls),1)
    def test_create_timeout_retries_when_card_not_committed(self):
        import requests
        d=N(source_label="spot"); api=Mock()
        api.call.side_effect=[
            {"data":{"id":"p","title":"ICT","parentDocumentId":"r","collectionId":"c"}},
            {"data":{"id":"r","title":"OpenWawes","parentDocumentId":None,"collectionId":"c"}},
            {"data":[]},{"data":[]},
            requests.Timeout("read timed out"),
            {"data":[]},
            {"data":{"id":"new","parentDocumentId":"p","collectionId":"c"}},
            {"data":{}}]
        f=ch.Frame("M15",900,bars(20,900),[],[],[],[],"demo")
        with patch.object(yj,"YonoteAPI",return_value=api),patch.object(yj.time,"sleep"),\
             patch.object(ch,"capture_frames",return_value=[f]),patch.object(ch,"render_chart",return_value=b"png"),\
             patch.object(yj,"upload_png",return_value="https://example/image"):
            result=yj.publish_signal("ICT",sig(),N(data=d),("token","base","r","p",{"storage"}))
        self.assertEqual(result,"created, 1 charts")
        create_calls=[c for c in api.call.call_args_list if c.args[0]=="documents.create"]
        self.assertEqual(len(create_calls),2)

if __name__=='__main__': unittest.main()
