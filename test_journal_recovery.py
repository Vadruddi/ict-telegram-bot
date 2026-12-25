import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace as N
import requests
import yonote_journal as yj
import journal_charts as ch
from test_journal import sig, bars

class ConnectionRecoveryTests(unittest.TestCase):
    def test_storage_connection_reset_retries_same_attachment(self):
        aid="497f6eca-6276-4993-bfeb-53cbbbba6f08"
        api=Mock(); api.base="https://yonote.example"; api.token="secret"
        api.call.return_value={"data":{"uploadUrl":"https://storage.example/upload","form":{"key":"png"},
            "attachment":{"id":aid,"url":"/api/attachments.redirect?id="+aid}}}
        upload=Mock(status_code=204)
        redirect=Mock(status_code=302,headers={"Location":"https://storage.example/download"})
        download=Mock(status_code=200,content=b"png")
        with patch("requests.post",side_effect=[requests.ConnectionError("reset"),upload,redirect]) as post,patch("requests.get",return_value=download),patch("time.sleep"):
            try: url=yj.upload_png(api,"doc","test.png",b"png",{"storage.example"})
            except requests.ConnectionError: self.fail("transient storage failure lost chart")
        self.assertEqual(url,"https://yonote.example/api/attachments.redirect?id="+aid)
        self.assertEqual(api.call.call_count,1)
        self.assertEqual(post.call_args_list[0].args,post.call_args_list[1].args)
        self.assertEqual(post.call_args_list[0].kwargs["files"],post.call_args_list[1].kwargs["files"])
        self.assertNotIn("headers",post.call_args_list[0].kwargs)

    def test_failed_image_does_not_discard_successful_ones(self):
        api=Mock()
        api.call.side_effect=[{"data":{"id":"p","title":"ICT","parentDocumentId":"r","collectionId":"c"}},
            {"data":{"id":"r","title":"VahaTrade Signals","parentDocumentId":None,"collectionId":"c"}},
            {"data":[]},{"data":[]},{"data":{"id":"new","parentDocumentId":"p","collectionId":"c"}},{"data":{}}]
        f1=ch.Frame("M15",900,bars(20,900),[],[],[],[],"demo")
        f2=ch.Frame("M5",300,bars(20,300),[],[],[],[],"demo")
        with patch.object(yj,"YonoteAPI",return_value=api),patch.object(ch,"capture_frames",return_value=[f1,f2]),patch.object(ch,"render_chart",return_value=b"png"),patch.object(yj,"upload_png",side_effect=["https://example/original",requests.ConnectionError("persistent"),"https://example/m5"]):
            try: result=yj.publish_signal("ICT",sig(),N(data=N(source_label="spot")),("token","base","r","p",{"storage"}),original_png=b"original")
            except requests.ConnectionError: self.fail("failed image discarded earlier successful images")
        self.assertIn("2 charts",result)
        self.assertIn("M15",result)
        updates=[c.args[1] for c in api.call.call_args_list if c.args[0]=="documents.update"]
        self.assertEqual(len(updates),1)
        self.assertIn("https://example/original",updates[0]["text"])
        self.assertIn("https://example/m5",updates[0]["text"])
        self.assertEqual(sum(c.args[0]=="documents.create" for c in api.call.call_args_list),1)

    def test_lost_append_response_does_not_duplicate_links(self):
        url="https://yonote.example/api/attachments.redirect?id=497f6eca-6276-4993-bfeb-53cbbbba6f08"
        api=Mock()
        api.call.side_effect=[{"data":{"id":"p","title":"ICT","parentDocumentId":"r","collectionId":"c"}},
            {"data":{"id":"r","title":"VahaTrade Signals","parentDocumentId":None,"collectionId":"c"}},
            {"data":[]},{"data":[]},{"data":{"id":"new","parentDocumentId":"p","collectionId":"c"}},requests.ConnectionError("response lost")]
        api.markdown.return_value="![Original-bot]("+url+")"
        with patch.object(yj,"YonoteAPI",return_value=api),patch.object(ch,"capture_frames",return_value=[]),patch.object(yj,"upload_png",return_value=url),patch("time.sleep"):
            try: result=yj.publish_signal("ICT",sig(),N(data=N(source_label="spot")),("token","base","r","p",{"storage"}),original_png=b"original")
            except requests.ConnectionError: self.fail("lost response was not reconciled")
        self.assertEqual(result,"created, 1 charts")
        self.assertEqual(sum(c.args[0]=="documents.update" for c in api.call.call_args_list),1)
        api.markdown.assert_called_once_with("new")
