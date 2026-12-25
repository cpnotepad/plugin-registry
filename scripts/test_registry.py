# SPDX-License-Identifier: MIT
import copy,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
import registry as r

def fixture(owner="alice", vers="1.0.0"):
    pid=f"{owner}-sample"
    data=r.canon({"id":pid,"name":"Sample","version":vers,"format":"notepadcp-plugin","permissions":["commands"],
                  "commands":[{"id":pid+"-upper","name":"Upper","action":{"op":"uppercase"}}]})
    meta={"id":pid,"name":"Sample","description":"Example","version":vers,"license":"MIT","sdk":1,
          "min_app":"0.3.5","max_app_exclusive":None,"platforms":["all"],
          "source":f"https://github.com/{owner}/sample/releases/download/v{vers}/{pid}.json","size":len(data),"sha256":r.sha(data)}
    return meta,data

def issue(meta,owner="alice",number=1):
    values=(meta["id"],meta["name"],meta["description"],meta["version"],meta["license"],str(meta["sdk"]),
            meta["min_app"],meta["max_app_exclusive"] or "_No response_",", ".join(meta["platforms"]),
            meta["source"].split("/releases/download/")[0],meta["source"],meta["sha256"],str(meta["size"]),
            "\n".join(r.CONFIRMATIONS))
    body="\n\n".join("### "+heading+"\n\n"+value for heading,value in zip(r.FORM_FIELDS,values))
    return {"number":number,"state":"open","user":{"login":owner},"labels":[{"name":"plugin-submission"}],"body":body}

class RegistryTests(unittest.TestCase):
    def test_submission_binding(self):
        meta,_=fixture()
        owner,accepted,digest=r.parse_issue(issue(meta))
        self.assertEqual(owner,"alice");self.assertEqual(accepted,meta)
        self.assertNotEqual(digest,r.parse_issue(issue(meta,number=2))[2])
        rendered=issue(meta);rendered["body"]=rendered["body"].replace("- [x]","- [X]")
        self.assertEqual(digest,r.parse_issue(rendered)[2])
        edited=meta|{"description":"different"}
        self.assertNotEqual(digest,r.parse_issue(issue(edited))[2])
        bad=issue(meta);bad["body"]+="\nexecute me"
        with self.assertRaises(ValueError):r.parse_issue(bad)
        with self.assertRaises(ValueError):r.parse_issue(issue(meta,owner="bob"))
        normal=issue(meta);normal["labels"]=[]
        with self.assertRaises(ValueError):r.parse_issue(normal)
        injected=issue(meta);injected["body"]=injected["body"].replace("### Version","### Official\n\ntrue\n\n### Version")
        with self.assertRaises(ValueError):r.parse_issue(injected)
        unchecked=issue(meta);unchecked["body"]=unchecked["body"].replace("- [x]","- [ ]",1)
        with self.assertRaises(ValueError):r.parse_issue(unchecked)
        with self.assertRaises(ValueError):r.strict_json('{"id":1,"id":2}')

    def test_metadata_rejects_unsafe_values(self):
        meta,_=fixture()
        for changes in [
            {"source":"https://127.0.0.1/test.json"},{"source":"https://github.com@evil.test/file"},
            {"source":"https://github.com/alice/sample/releases/download/v1.0.0/../alice-sample.json"},
            {"source":"https://github.com/bob/sample/releases/download/v1.0.0/alice-sample.json"},
            {"id":"notepadcp-core-themes"},{"license":"unknown"},{"version":"01.0.0"},
            {"size":r.MAX_PACKAGE+1},{"sha256":"f"*63},{"platforms":["all","linux-x86_64"]},
            {"sdk":True},{"min_app":"1.1.0","max_app_exclusive":"1.0.0"},{"unknown":"field"},{"official":True},
        ]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):r.validate_metadata(meta|changes,"alice")

    def test_artifact_integrity(self):
        meta,data=fixture()
        r.verify_artifact(meta,data)
        for altered in [data+b" ",data.replace(b"uppercase",b"lowercase"),b"PK\x03\x04"]:
            with self.assertRaises(ValueError):r.verify_artifact(meta,altered)
        other=data.replace(b"Sample",b"Rogue!")
        with self.assertRaises(ValueError):r.verify_artifact(meta|{"sha256":r.sha(other),"size":len(other)},other)

    def test_version_and_revoke(self):
        meta,data=fixture()
        with tempfile.TemporaryDirectory() as directory,patch.object(r,"ROOT",Path(directory)):
            (r.ROOT/"index.json").write_text('{"schema":1,"plugins":[]}')
            empty=r.check_index();entry=r.candidate(empty,"alice",meta)
            r.commit_candidate(empty,entry,data)
            current=r.check_index()
            self.assertEqual(len(current["plugins"]),1)
            self.assertIsNone(r.candidate(current,"alice",meta))
            with self.assertRaises(ValueError):r.candidate(current,"alice",meta|{"description":"changed"})
            with self.assertRaises(ValueError):r.candidate(current,"bob",meta)
            upgraded,new_bytes=fixture(vers="1.1.0")
            updated=r.candidate(current,"alice",upgraded)
            r.commit_candidate(current,updated,new_bytes)
            self.assertEqual((r.ROOT/"artifacts/alice-sample/1.0.0.json").read_bytes(),data)
            current=r.check_index()
            with self.assertRaises(ValueError):r.candidate(current,"alice",meta)
            current["plugins"][0]["status"]="revoked"
            (r.ROOT/"index.json").write_bytes(r.canon(current))
            self.assertEqual(r.check_index()["plugins"][0]["status"],"revoked")
            with self.assertRaises(ValueError):r.candidate(current,"alice",upgraded)

    def test_official_is_registry_owned_not_submitter_metadata(self):
        meta,data=fixture()
        empty={"schema":1,"plugins":[]}
        self.assertFalse(r.candidate(empty,"alice",meta)["official"])
        with self.assertRaises(ValueError):
            r.validate_metadata(meta|{"official":True},"alice")
        official,artifact=fixture(owner=r.OWNER)
        entry=r.candidate(empty,r.OWNER,official)
        self.assertTrue(entry["official"])
        with tempfile.TemporaryDirectory() as directory,patch.object(r,"ROOT",Path(directory)):
            (r.ROOT/"index.json").write_bytes(r.canon(empty))
            r.commit_candidate(empty,r.candidate(empty,"alice",meta),data)
            current=r.check_index()
            current["plugins"][0]["official"]=True
            (r.ROOT/"index.json").write_bytes(r.canon(current))
            with self.assertRaises(ValueError):r.check_index()
    def test_approval_identity_and_live_edit(self):
        meta,_=fixture()
        submitted=issue(meta);digest=r.parse_issue(submitted)[2]
        event={"action":"created","sender":{"login":r.OWNER},"issue":submitted,
               "comment":{"id":7,"user":{"login":r.OWNER},"body":"/approve "+digest}}
        env={"GITHUB_REPOSITORY":r.REPO,"GITHUB_REF":"refs/heads/main",
             "GITHUB_ACTOR":r.OWNER,"GITHUB_TRIGGERING_ACTOR":r.OWNER}
        with patch.dict(os.environ,env,clear=True):
            self.assertEqual(r.authorized_event(event),(1,7,digest))
            forged=copy.deepcopy(event);forged["sender"]["login"]="alice"
            with self.assertRaises(ValueError):r.authorized_event(forged)
            with patch.dict(os.environ,{"GITHUB_TRIGGERING_ACTOR":"alice"}),self.assertRaises(ValueError):r.authorized_event(event)
        comment=event["comment"]|{"issue_url":f"https://api.github.com/repos/{r.REPO}/issues/1"}
        with patch.object(r,"api",side_effect=[submitted,comment]):
            self.assertEqual(r.current_approval(1,7,digest),("alice",meta))
        with patch.object(r,"api",side_effect=[issue(meta|{"description":"edited"}),comment]),self.assertRaises(ValueError):
            r.current_approval(1,7,digest)
        with patch.object(r,"api",side_effect=[submitted,comment|{"body":"/approve "+"f"*64}]),self.assertRaises(ValueError):
            r.current_approval(1,7,digest)

if __name__=="__main__":unittest.main()
