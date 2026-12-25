# SPDX-License-Identifier: MIT
import base64,copy,hashlib,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request
import registry as r

COMMIT="a"*40
REPO="alice/sample"
UID=42
LICENSE=b"Example MIT notice retained in this mocked fixture"
LICENSE_BLOB=hashlib.sha1(b"blob "+str(len(LICENSE)).encode()+b"\0"+LICENSE).hexdigest()
def issue(repo=REPO,tag=None,asset=None,number=1):
    return {"number":number,"state":"open","user":{"login":repo.split("/")[0],"id":UID,"type":"User"},
            "labels":[{"name":"plugin-submission"}],"body":"### GitHub repository\n\nhttps://github.com/"+repo+
                "\n\n### Release tag\n\n"+(tag or "_No response_")+"\n\n### Plugin JSON filename\n\n"+(asset or "_No response_")}

def make_asset(repo,tag,name,data,asset_id):
    return {"id":asset_id,"name":name,"state":"uploaded","size":len(data),"digest":"sha256:"+r.sha(data),
        "browser_download_url":f"https://github.com/{repo}/releases/download/{tag}/{name}","download_count":0,
        "created_at":"2026-01-01","updated_at":"2026-01-01"}

def mock_source(repo=REPO,tag="v1.0.0",owner_id=UID,asset_name="distribution.json",sidecar=True):
    owner=repo.split("/")[0];pid=owner+"-sample";vers=tag.removeprefix("v")
    data=r.canon({"id":pid,"name":"Sample","version":vers,"format":"notepadcp-plugin","permissions":["commands"],
                 "commands":[{"id":pid+"-upper","name":"Upper","action":{"op":"uppercase"}}]})
    metadata=r.canon({"schema":1,"id":pid,"sdk":1,"min_app":"0.3.6","platforms":["all"],"description":"Sample transform"})
    package=make_asset(repo,tag,asset_name,data,100)
    meta_asset=make_asset(repo,tag,pid+".marketplace.json",metadata,101)
    assets=[package]+([meta_asset] if sidecar else [])
    details={"id":10,"tag_name":tag,"draft":False,"prerelease":False,"published_at":"2026-01-01",
             "html_url":f"https://github.com/{repo}/releases/tag/{tag}","assets":assets}
    repo_info={"id":51,"full_name":repo,"private":False,"visibility":"public","description":"A plugin",
              "owner":{"login":owner,"id":owner_id,"type":"User"}}
    pinned_license={"license":{"spdx_id":"MIT"},"sha":LICENSE_BLOB,"type":"file","encoding":"base64","size":len(LICENSE),"content":base64.b64encode(LICENSE).decode()}
    url_data={package["browser_download_url"]:data,meta_asset["browser_download_url"]:metadata}
    def api(name,path="",limit=r.MAX_API):
        if name.lower()!=repo.lower():raise AssertionError("wrong repo")
        if not path:return copy.deepcopy(repo_info)
        if path in ("releases/latest","releases/tags/"+tag):return copy.deepcopy(details)
        if path=="git/ref/tags/"+tag:return {"ref":"refs/tags/"+tag,"object":{"type":"commit","sha":COMMIT}}
        if path=="license?ref="+COMMIT:return copy.deepcopy(pinned_license)
        if path=="contents/notepadcp-marketplace.json?ref="+COMMIT:
            if sidecar is None:
                return {"type":"file","path":"notepadcp-marketplace.json","encoding":"base64","size":len(metadata),"content":base64.b64encode(metadata).decode(),
                        "sha":hashlib.sha1(b"blob "+str(len(metadata)).encode()+b"\0"+metadata).hexdigest()}
            raise HTTPError(path,404,"",{},None)
        raise AssertionError("unexpected path "+path)
    def request(url,limit,*args,**kwargs):
        assert limit<=r.MAX_PACKAGE,"unbounded fetch"
        if url not in url_data:raise AssertionError("unexpected download")
        return url_data[url]
    return repo_info,details,pinned_license,url_data,api,request

def resolve_fixture(**kwargs):
    source=mock_source(**kwargs);_,_,_,_,api,request=source
    with patch.object(r,"public_api",side_effect=api),patch.object(r,"request_bytes",side_effect=request):
        payload,data,license_bytes=r.resolve(r.parse_issue(issue(repo=kwargs.get("repo",REPO))))
    return payload,data,license_bytes

class RegistryTests(unittest.TestCase):
    def test_first_party_owner_release_without_fabricated_issue(self):
        repo="cpnotepad/plugin-json-tools"
        _,_,_,_,public,download=mock_source(repo=repo,owner_id=r.OWNER_ID)
        def public_api(name,path="",limit=r.MAX_API):
            if name==r.REPO:
                return {"private":False,"owner":{"id":r.OWNER_ID,"login":r.OWNER},"permissions":{"admin":True}}
            return public(name,path,limit)
        def request(url,limit,*args,**kwargs):
            if url=="https://api.github.com/user":
                return r.canon({"login":r.OWNER,"id":r.OWNER_ID,"type":"User"})
            return download(url,limit,*args,**kwargs)
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/"index.json").write_text('{"schema":1,"plugins":[]}')
            with patch.object(r,"ROOT",root),patch.object(r,"public_api",side_effect=public_api),patch.object(r,"request_bytes",side_effect=request):
                r.owner_release("https://github.com/"+repo,"v1.0.0","distribution.json")
                index=r.check_index()
                self.assertEqual(len(index["plugins"]),1)
                entry=index["plugins"][0]
                self.assertTrue(entry["official"])
                receipt=r.preserved_provenance(entry)
                self.assertEqual(receipt["candidate"]["submission"]["kind"],"owner-release")
                self.assertNotIn("number",receipt["candidate"]["submission"])
                r.owner_release("https://github.com/"+repo,"v1.0.0","distribution.json")
                with self.assertRaises(ValueError):
                    r.owner_release("https://github.com/alice/sample","v1.0.0","distribution.json")
            with patch.object(r,"ROOT",root),patch.object(r,"request_bytes",return_value=r.canon({"login":"alice","id":42,"type":"User"})):
                with self.assertRaises(ValueError):
                    r.owner_release("https://github.com/"+repo,"v1.0.0","distribution.json")

    def test_minimal_form_and_ordinary_issue(self):
        sub=r.parse_issue(issue())
        self.assertEqual((sub["repo"],sub["tag"],sub["asset"]),(REPO,None,None))
        self.assertEqual(r.parse_issue(issue(tag="v1.0.0",asset="distribution.json"))["asset"],"distribution.json")
        optional=issue();optional["body"]="### GitHub repository\n\nhttps://github.com/alice/sample"
        self.assertIsNone(r.parse_issue(optional)["tag"])
        for changes in [
            {"labels":[]},{"pull_request":{}|{"url":"anything"}},
            {"body":"### GitHub repository\n\nhttps://github.com/alice/sample\n### Official\ntrue"},
            {"body":"### GitHub repository\n\nhttps://github.com@evil.test/alice/sample"},
            {"body":"### GitHub repository\n\nhttps://github.com/bob/sample"},
            {"body":issue(asset="../x.json")["body"]},{"body":issue(tag="v1.0.0-beta")["body"]},
        ]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):r.parse_issue(issue()|changes)
        with self.assertRaises(ValueError):r.strict_json(b'{"id":1,"id":2}')
        with self.assertRaises(UnicodeError):r.strict_json('{"id":1}'.encode("utf-16"))

    def test_auto_resolution_and_alternative_asset_name(self):
        payload,data,license_bytes=resolve_fixture(tag="1.0.0")
        self.assertEqual(payload["metadata"]["source"],"https://github.com/alice/sample/releases/download/1.0.0/distribution.json")
        self.assertEqual(payload["metadata"]["sha256"],r.sha(data))
        self.assertEqual(payload["metadata"]["license"],"MIT")
        self.assertEqual(payload["pin"]["commit"],COMMIT)
        self.assertEqual(payload["pin"]["asset"]["asset_id"],100)
        self.assertEqual(payload["pin"]["license_sha256"],r.sha(license_bytes))
        # Same input and report generation is idempotent, a new report is not.
        self.assertEqual(r.approval_digest(payload,"11"),r.approval_digest(payload,"11"))
        self.assertNotEqual(r.approval_digest(payload,"11"),r.approval_digest(payload,"12"))
        self.assertIn("/approve ",r.report_body(payload,"11"))

    def test_labels_match_client_control_character_policy(self):
        payload,_,_=resolve_fixture()
        for field in ("name","description"):
            for control in ("\u0000","\u007f","\u0085","\u009f","\u202e","\u2067"):
                bad=copy.deepcopy(payload["metadata"])
                bad[field]="Title"+control+"suffix"
                with self.assertRaises(ValueError):
                    r.validate_metadata(bad,"alice")
        r.validate_metadata(payload["metadata"],"alice")

    def test_pinned_metadata_file_fallback_and_missing_metadata(self):
        payload,_,_=resolve_fixture(sidecar=None)
        self.assertEqual(payload["pin"]["marketplace_metadata"]["source_file"],"notepadcp-marketplace.json")
        with self.assertRaisesRegex(ValueError,"marketplace.json"):
            resolve_fixture(sidecar=False)

    def test_private_transfer_draft_and_license_rejection(self):
        for mutate,problem in [
            (lambda repo,rel,lic:repo.update(private=True,visibility="private"),"public"),
            (lambda repo,rel,lic:repo["owner"].update(id=99),"ownership"),
            (lambda repo,rel,lic:rel.update(draft=True),"published stable"),
            (lambda repo,rel,lic:rel.update(prerelease=True),"published stable"),
            (lambda repo,rel,lic:lic.update(license={"spdx_id":"NOASSERTION"}),"SPDX"),
        ]:
            repo,rel,lic,_,api,request=mock_source()
            mutate(repo,rel,lic)
            with patch.object(r,"public_api",side_effect=api),patch.object(r,"request_bytes",side_effect=request),self.assertRaisesRegex(ValueError,problem):
                r.resolve(r.parse_issue(issue()))

    def test_ambiguous_asset_and_artifact_hash_rejection(self):
        repo,rel,lic,data,api,request=mock_source()
        extra=make_asset(REPO,"v1.0.0","second.json",next(iter(data.values())),103)
        rel["assets"].append(extra);data[extra["browser_download_url"]]=next(iter(data.values()))
        with patch.object(r,"public_api",side_effect=api),patch.object(r,"request_bytes",side_effect=request):
            with self.assertRaisesRegex(ValueError,"multiple valid"):r.resolve(r.parse_issue(issue()))
            payload,_,_=r.resolve(r.parse_issue(issue(asset="distribution.json")))
            self.assertEqual(payload["pin"]["asset"]["filename"],"distribution.json")
        del rel["assets"][-1]
        rel["assets"][0]["digest"]="sha256:"+"0"*64
        with patch.object(r,"public_api",side_effect=api),patch.object(r,"request_bytes",side_effect=request),self.assertRaisesRegex(ValueError,"SHA-256"):
            r.resolve(r.parse_issue(issue()))

    def test_source_or_asset_change_invalidates_review(self):
        payload,_,_=resolve_fixture()
        digest=r.approval_digest(payload,"15")
        for key,value in [("commit","b"*40),("release_id",11),("repository_id",55)]:
            changed=copy.deepcopy(payload);changed["pin"][key]=value
            self.assertNotEqual(digest,r.approval_digest(changed,"15"))
        changed=copy.deepcopy(payload);changed["pin"]["asset"]["asset_id"]=555
        self.assertNotEqual(digest,r.approval_digest(changed,"15"))
        changed=copy.deepcopy(payload);changed["submission"]["input_sha256"]="f"*64
        self.assertNotEqual(digest,r.approval_digest(changed,"15"))

    def test_bot_report_identity_and_actual_approval(self):
        payload,data,notice=resolve_fixture();sub=payload["submission"];gen="21"
        digest=r.approval_digest(payload,gen)
        comment={"id":7,"body":"/approve "+digest,"user":{"login":r.OWNER},"issue_url":f"https://api.github.com/repos/{r.REPO}/issues/1"}
        event={"action":"created","sender":{"login":r.OWNER},"comment":comment,"issue":issue()}
        env={"GITHUB_REPOSITORY":r.REPO,"GITHUB_REF":"refs/heads/main","GITHUB_ACTOR":r.OWNER,"GITHUB_TRIGGERING_ACTOR":r.OWNER}
        good_bot={"id":88,"body":r.report_body(payload,gen),"issue_url":comment["issue_url"],"user":{"login":"github-actions[bot]","id":r.BOT_ID,"type":"Bot"}}
        forged=copy.deepcopy(good_bot);forged["user"]["id"]=999
        def api(path,*a,**kw):
            if path=="issues/1":return issue()
            if path=="issues/comments/7":return comment
            if path.startswith("issues/1/comments?"):return [forged,good_bot]
            raise AssertionError(path)
        with patch.dict(os.environ,env,clear=True):
            self.assertEqual(r.authorized_event(event),(1,7,digest))
            with patch.dict(os.environ,{"GITHUB_TRIGGERING_ACTOR":"alice"}),self.assertRaises(ValueError):r.authorized_event(event)
            with patch.object(r,"api",side_effect=api),patch.object(r,"resolve",return_value=(payload,data,notice)):
                self.assertEqual(r.current_approval(1,7,digest),(payload,data,notice,gen))
                changed=copy.deepcopy(payload);changed["pin"]["asset"]["asset_id"]+=1
                with patch.object(r,"resolve",return_value=(changed,data,notice)),self.assertRaisesRegex(ValueError,"changed"):
                    r.current_approval(1,7,digest)
                with tempfile.TemporaryDirectory() as directory,patch.object(r,"ROOT",Path(directory)):
                    (r.ROOT/"index.json").write_bytes(r.canon({"schema":1,"plugins":[]}))
                    receipt=r.ROOT/"receipt.json"
                    r.prepare_approval(event,receipt)
                    self.assertTrue(receipt.exists())
                    entry=r.check_index()["plugins"][0]
                    self.assertFalse(entry["official"])
                    self.assertEqual(r.license_path(entry).read_bytes(),notice)
                    self.assertEqual(r.preserved_provenance(entry)["digest"],digest)
                    r.prepare_approval(event,receipt) # idempotent
                    with patch.object(r,"resolve",return_value=(changed,data,notice)),self.assertRaises(ValueError):
                        r.guard(event,receipt)
                    r.license_path(entry).write_bytes(b"tamper")
                    with self.assertRaisesRegex(ValueError,"license mismatch"):r.check_index()

    def test_registry_marker_and_version_policy(self):
        payload,data,notice=resolve_fixture(repo="cpnotepad/sample");meta=payload["metadata"]
        empty={"schema":1,"plugins":[]}
        entry=r.candidate(empty,"cpnotepad",meta)
        self.assertTrue(entry["official"])
        with self.assertRaises(ValueError):r.validate_metadata(meta|{"official":True},"cpnotepad")
        with tempfile.TemporaryDirectory() as directory,patch.object(r,"ROOT",Path(directory)):
            (r.ROOT/"index.json").write_bytes(r.canon(empty));g="7"
            r.commit_candidate(empty,entry,data,{"generation":g,"digest":r.approval_digest(payload,g),"candidate":payload},notice)
            index=r.check_index()
            self.assertIsNone(r.candidate(index,"cpnotepad",meta))
            with self.assertRaises(ValueError):r.candidate(index,"cpnotepad",meta|{"description":"changed"})
            with self.assertRaises(ValueError):r.candidate(index,"alice",meta)
            index["plugins"][0]["status"]="revoked";(r.ROOT/"index.json").write_bytes(r.canon(index))
            with self.assertRaises(ValueError):r.candidate(r.check_index(),"cpnotepad",meta)
            index["plugins"][0]["official"]=False;(r.ROOT/"index.json").write_bytes(r.canon(index))
            with self.assertRaises(ValueError):r.check_index()

    def test_redirect_restrictions_token_not_sent_to_asset(self):
        api_req=Request("https://api.github.com/repos/alice/sample")
        api_req.add_unredirected_header("Authorization","Bearer fake")
        with self.assertRaises(ValueError):r.Redirect().redirect_request(api_req,None,302,"Found",{},"https://release-assets.githubusercontent.com/x")
        download=Request("https://github.com/alice/sample/releases/download/v1.0.0/p.json")
        redirect=r.Redirect().redirect_request(download,None,302,"Found",{},"https://release-assets.githubusercontent.com/x")
        self.assertFalse(redirect.has_header("Authorization"))
        with self.assertRaises(ValueError):r.Redirect().redirect_request(download,None,302,"Found",{},"https://evil.test/x")
        with self.assertRaises(ValueError):r.request_bytes("https://127.0.0.1/private",10)

    def test_finalize_rechecks_remote_and_closes_only_after_publish(self):
        payload,data,notice=resolve_fixture();sub=payload["submission"];gen="21";digest=r.approval_digest(payload,gen)
        comment={"id":7,"body":"/approve "+digest,"user":{"login":r.OWNER},"issue_url":f"https://api.github.com/repos/{r.REPO}/issues/1"}
        event={"action":"created","sender":{"login":r.OWNER},"comment":comment,"issue":issue()}
        env={"GITHUB_REPOSITORY":r.REPO,"GITHUB_REF":"refs/heads/main","GITHUB_ACTOR":r.OWNER,"GITHUB_TRIGGERING_ACTOR":r.OWNER,"REGISTRY_COMMIT":COMMIT}
        writes=[]
        def api(path,method="GET",body=None,limit=r.MAX_API):
            if method!="GET":writes.append((path,method,body));return {}
            if path=="git/ref/heads/main":return {"object":{"sha":COMMIT}}
            if path=="issues/1":return issue()
            raise AssertionError(path)
        with tempfile.TemporaryDirectory() as directory,patch.object(r,"ROOT",Path(directory)),patch.dict(os.environ,env,clear=True):
            empty={"schema":1,"plugins":[]};(r.ROOT/"index.json").write_bytes(r.canon(empty))
            entry=r.candidate(empty,sub["owner"],payload["metadata"])
            r.commit_candidate(empty,entry,data,{"generation":gen,"digest":digest,"candidate":payload},notice)
            receipt=r.ROOT/"receipt.json";receipt.write_bytes(r.canon({"number":1,"comment_id":7,"digest":digest,"generation":gen,"candidate":payload}))
            with patch.object(r,"api",side_effect=api),patch.object(r,"live_approval",return_value=(sub,gen)),patch.object(r,"bot_comment",return_value=({"id":88},(gen,sub["input_sha256"],digest))):
                r.finalize(event,receipt)
                self.assertEqual(writes[-1],("issues/1","PATCH",{"state":"closed","state_reason":"completed"}))
                self.assertIn(COMMIT,writes[0][2]["body"])
            writes.clear()
            with patch.object(r,"api",return_value={"object":{"sha":"b"*40}}),self.assertRaisesRegex(ValueError,"remote main"):r.finalize(event,receipt)
            self.assertFalse(writes)
if __name__=="__main__":unittest.main()
