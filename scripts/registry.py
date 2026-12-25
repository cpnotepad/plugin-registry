#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate inert submissions and mirror exactly a maintainer-approved artifact."""
import argparse
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
REPO = "cpnotepad/plugin-registry"
OWNER = "cpnotepad"
MAX_PACKAGE = 256 * 1024
MAX_INDEX = 1024 * 1024
MAX_ENTRIES = 512
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")
IDENT = re.compile(r"[a-z][a-z0-9._-]{0,63}")
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})")
HASH = re.compile(r"[0-9a-f]{64}")
LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "MPL-2.0",
            "GPL-2.0-only", "GPL-2.0-or-later", "GPL-3.0-only", "GPL-3.0-or-later",
            "LGPL-2.1-only", "LGPL-2.1-or-later", "LGPL-3.0-only", "LGPL-3.0-or-later", "Unlicense", "Zlib"}
PLATFORMS = {"all", "windows-x86_64", "windows-aarch64", "linux-x86_64", "linux-aarch64",
             "macos-x86_64", "macos-aarch64"}
FIELDS = {"id", "name", "description", "version", "license", "sdk", "min_app",
          "max_app_exclusive", "platforms", "source", "sha256", "size"}

def require(ok, message):
    if not ok:
        raise ValueError(message)

def strict_json(data):
    def pairs(items):
        result = {}
        for k, v in items:
            require(k not in result, "duplicate JSON key")
            result[k] = v
        return result
    return json.loads(data, object_pairs_hook=pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("non-finite JSON number")))

def canon(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")

def sha(data):
    return hashlib.sha256(data).hexdigest()

def version(s):
    require(isinstance(s, str) and VERSION.fullmatch(s), "expected stable numeric x.y.z")
    return tuple(int(n) for n in s.split("."))

def label(s, limit):
    return isinstance(s, str) and bool(s.strip()) and len(s.encode("utf-8")) <= limit and not any(ord(c) < 32 or ord(c) == 127 or 0x202a <= ord(c) <= 0x202e or 0x2066 <= ord(c) <= 0x2069 for c in s)

def validate_metadata(meta, owner):
    require(isinstance(owner, str) and LOGIN.fullmatch(owner), "invalid GitHub contributor")
    require(isinstance(meta, dict) and set(meta) == FIELDS, "metadata fields do not match schema")
    pid = meta["id"]
    require(isinstance(pid, str) and IDENT.fullmatch(pid) and pid.startswith(owner.lower() + "-") and not (pid.startswith("notepadcp-") or pid.startswith("user-language-")), "id must be namespaced to the submitter; reserved IDs are forbidden")
    require(label(meta["name"], 100) and label(meta["description"], 500), "invalid name/description")
    ver = version(meta["version"])
    low = version(meta["min_app"])
    high = version(meta["max_app_exclusive"]) if meta["max_app_exclusive"] is not None else None
    require(high is None or low < high, "invalid host version range")
    require(type(meta["sdk"]) is int and 1 <= meta["sdk"] <= 65535, "invalid SDK number")
    require(isinstance(meta["license"], str) and meta["license"] in LICENSES, "license must be a supported SPDX identifier")
    platforms = meta["platforms"]
    require(isinstance(platforms,list) and 1 <= len(platforms) <= len(PLATFORMS)
            and all(isinstance(p,str) and p in PLATFORMS for p in platforms)
            and len(set(platforms)) == len(platforms) and ("all" not in platforms or platforms == ["all"]),
            "invalid platform list")
    require(type(meta["size"]) is int and 0 < meta["size"] <= MAX_PACKAGE, "invalid artifact size")
    require(isinstance(meta["sha256"],str) and HASH.fullmatch(meta["sha256"]), "invalid SHA-256")
    url = meta["source"]
    require(isinstance(url,str) and len(url) <= 300, "invalid source URL")
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)/releases/download/v([0-9.]+)/([a-z0-9._-]+)\.json", url)
    require(match and match[1].lower() == owner.lower() and PROJECT.fullmatch(match[2]) and match[2] not in (".","..") and match[3] == meta["version"] and match[4] == pid, "source must be the contributor's exact GitHub Release JSON URL")
    return meta

FORM_FIELDS = (
    "Plugin ID", "Plugin name", "Description", "Version", "License", "Plugin SDK version",
    "Minimum NotepadCP version", "Maximum NotepadCP version (exclusive)", "Supported platforms",
    "Source repository", "Release JSON asset URL", "SHA-256", "Artifact size (bytes)",
    "Contributor confirmations",
)
CONFIRMATIONS = (
    "- [x] I control the source repository and have permission to distribute this plugin.",
    "- [x] The submitted JSON is the exact reviewed release asset and contains no secrets.",
)

def parse_issue(issue):
    require(isinstance(issue,dict) and issue.get("state") == "open" and not issue.get("pull_request"), "not an open submission issue")
    require(any(isinstance(label,dict) and label.get("name")=="plugin-submission" for label in issue.get("labels",[])), "not a plugin submission form")
    number = issue.get("number")
    require(type(number) is int and 0 < number <= 2**31, "invalid issue number")
    owner = issue.get("user",{}).get("login")
    body = issue.get("body") or ""
    require(isinstance(body,str) and len(body.encode("utf-8")) <= 8192, "invalid issue body")
    parts=re.split(r"(?m)^### ([^\n]+)\n",body.replace("\r\n","\n"))
    require(not parts[0].strip() and tuple(parts[1::2])==FORM_FIELDS, "use the exact plugin submission form fields")
    values=dict(zip(parts[1::2],(value.strip() for value in parts[2::2])))
    # GitHub forms can render checked boxes with either lowercase or uppercase X.
    checked=tuple(re.sub(r"^- \[X\]", "- [x]",line.strip()) for line in values["Contributor confirmations"].splitlines() if line.strip())
    require(checked==CONFIRMATIONS,"required contributor confirmations were not accepted")
    require(re.fullmatch(r"[1-9][0-9]{0,4}",values["Plugin SDK version"]) and re.fullmatch(r"[1-9][0-9]{0,5}",values["Artifact size (bytes)"]),"SDK and size must be decimal integers")
    artifact=values["Release JSON asset URL"]
    require(artifact.split("/releases/download/")[0].lower()==values["Source repository"].lower(),"source repository does not match artifact")
    maximum=values["Maximum NotepadCP version (exclusive)"]
    if maximum in ("", "_No response_"):maximum=None
    meta={"id":values["Plugin ID"],"name":values["Plugin name"],"description":values["Description"],
          "version":values["Version"],"license":values["License"],"sdk":int(values["Plugin SDK version"]),
          "min_app":values["Minimum NotepadCP version"],"max_app_exclusive":maximum,
          "platforms":[item.strip() for item in values["Supported platforms"].split(",")],
          "source":artifact,"size":int(values["Artifact size (bytes)"]),"sha256":values["SHA-256"]}
    meta=validate_metadata(meta,owner)
    owner=owner.lower()
    digest=sha(canon({"issue":number,"owner":owner,"metadata":meta}))
    return owner,meta,digest

class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urlsplit(newurl)
        require(parts.scheme == "https" and parts.hostname in ("release-assets.githubusercontent.com","objects.githubusercontent.com")
                and parts.port in (None,443) and not parts.username and not parts.password and not parts.fragment,
                "unexpected download redirect")
        require(not req.full_url.startswith("https://api.github.com/"), "API requests cannot redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def bounded_get(url, limit, api=False):
    require((api and url.startswith("https://api.github.com/repos/"+REPO+"/")) or
            (not api and url.startswith("https://github.com/")), "unexpected request target")
    request = Request(url,headers={"User-Agent":"NotepadCP-Plugin-Registry","Accept":"application/vnd.github+json" if api else "application/octet-stream",
                                   "Accept-Encoding":"identity"})
    if api:
        token = os.environ.get("GH_TOKEN")
        require(token,"missing workflow token")
        request.add_unredirected_header("Authorization","Bearer "+token)
    with build_opener(Redirect()).open(request,timeout=30) as response:
        require(response.status == 200 and response.headers.get("Content-Encoding","identity") == "identity", "unexpected download response")
        length = response.headers.get("Content-Length")
        require(length is None or (length.isdigit() and int(length) <= limit), "oversized response")
        data=response.read(limit+1)
    require(0<len(data)<=limit,"response length exceeds limit")
    return data

def api(path):
    return strict_json(bounded_get("https://api.github.com/repos/"+REPO+"/"+path,64*1024,True))

def verify_artifact(meta, data):
    require(len(data)==meta["size"] and sha(data)==meta["sha256"],"artifact length or SHA-256 mismatch")
    manifest = strict_json(data)
    allowed={"format","id","name","version","permissions","themes","languages","commands","wasm_hex"}
    required={"format","id","name","version","permissions"}
    require(isinstance(manifest,dict) and required <= set(manifest) <= allowed and manifest["format"]=="notepadcp-plugin"
            and all(manifest[k]==meta[k] for k in ("id","name","version")),"artifact identity or format mismatch")
    contributions = []
    for field,perm,cap in (("themes","themes",32),("languages","syntax",64),("commands","commands",32)):
        values=manifest.get(field,[])
        require(isinstance(values,list) and len(values)<=cap and all(isinstance(x,dict) for x in values),"invalid contribution collection")
        if values:
            contributions.append(perm)
    permissions=manifest["permissions"]
    require(isinstance(permissions,list) and all(isinstance(p,str) for p in permissions) and bool(contributions) and sorted(permissions)==sorted(contributions),"permissions do not match contributions")
    wasm=manifest.get("wasm_hex")
    commands=manifest.get("commands",[])
    uses_wasm=any(isinstance(c.get("action"),dict) and c["action"].get("op")=="wasm" for c in commands)
    require((not uses_wasm and wasm is None) or (uses_wasm and isinstance(wasm,str) and 16<=len(wasm)<=131072 and len(wasm)%2==0 and re.fullmatch(r"[0-9a-fA-F]+",wasm) and wasm[:16].lower()=="0061736d01000000"),"invalid Wasm metadata")
    # Never execute uploaded code; the client performs full manifest/ABI validation and user review.

def artifact_path(entry):
    return ROOT / "artifacts" / entry["id"] / (entry["version"] + ".json")

def read_regular(path, max_size):
    st=path.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_size<=max_size, "invalid regular file")
    return path.read_bytes()

def check_index():
    raw=read_regular(ROOT/"index.json",MAX_INDEX)
    index=strict_json(raw)
    require(isinstance(index,dict) and set(index)=={"schema","plugins"} and type(index["schema"]) is int and index["schema"]==1 and isinstance(index["plugins"],list) and len(index["plugins"])<=MAX_ENTRIES,"invalid index schema")
    ids=[]
    for entry in index["plugins"]:
        require(isinstance(entry,dict) and set(entry)==FIELDS|{"owner","status","official"},"unexpected registry entry fields")
        owner=entry["owner"]
        require(isinstance(owner,str) and owner==owner.lower() and entry["status"] in ("active","revoked") and type(entry["official"]) is bool and entry["official"]==(owner==OWNER),"invalid owner/status")
        validate_metadata({k:entry[k] for k in FIELDS},owner)
        ids.append(entry["id"])
        path=artifact_path(entry)
        require(not path.parent.is_symlink() and not path.parent.parent.is_symlink(),"symlink artifact directory")
        verify_artifact(entry,read_regular(path,MAX_PACKAGE))
    require(ids==sorted(set(ids)),"index IDs must be unique and sorted")
    return index

def candidate(index, owner, meta):
    old=next((p for p in index["plugins"] if p["id"]==meta["id"]),None)
    new=meta|{"owner":owner,"status":"active","official":owner==OWNER}
    if old:
        require(old["owner"]==owner,"plugin owner cannot change")
        # Keep origin repository invariant even for a newer version.
        require(old["source"].split("/releases/download/")[0].lower()==new["source"].split("/releases/download/")[0].lower(),"source repository cannot change")
        if old==new:
            return None
        require(version(new["version"])>version(old["version"]),"version must strictly increase (revoked versions cannot be restored)")
    else:
        require(len(index["plugins"])<MAX_ENTRIES,"registry capacity exceeded")
    return new

def commit_candidate(index, entry, data):
    verify_artifact(entry,data)
    path=artifact_path(entry)
    path.parent.mkdir(parents=True,exist_ok=True)
    require(not path.parent.is_symlink() and not path.parent.parent.is_symlink(),"symlink artifact directory")
    # The versioned artifact is write-once; never replace bytes for an old version.
    with path.open("xb") as stream:
        stream.write(data)
    updated={"schema":1,"plugins":sorted([p for p in index["plugins"] if p["id"]!=entry["id"]]+[entry],key=lambda p:p["id"])}
    (ROOT/"index.json").write_text(json.dumps(updated,ensure_ascii=False,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    check_index()

def authorized_event(event):
    require(os.environ.get("GITHUB_REPOSITORY")==REPO and os.environ.get("GITHUB_REF")=="refs/heads/main"
            and os.environ.get("GITHUB_ACTOR")==OWNER and os.environ.get("GITHUB_TRIGGERING_ACTOR")==OWNER
            and event.get("action")=="created" and event.get("sender",{}).get("login")==OWNER,
            "only the repository owner can approve")
    comment=event.get("comment",{})
    require(comment.get("user",{}).get("login")==OWNER and type(comment.get("id")) is int,"invalid approver")
    match=re.fullmatch(r"/approve ([0-9a-f]{64})",comment.get("body") or "")
    require(match,"approval must contain the exact submission digest")
    number=event.get("issue",{}).get("number")
    require(type(number) is int and 0<number<=2**31 and not event["issue"].get("pull_request"),"invalid issue target")
    return number,comment["id"],match[1]

def current_approval(number, comment_id, digest):
    issue=api(f"issues/{number}")
    comment=api(f"issues/comments/{comment_id}")
    require(issue["number"]==number and comment["id"]==comment_id and comment.get("user",{}).get("login")==OWNER
            and comment.get("issue_url")=="https://api.github.com/repos/"+REPO+"/issues/"+str(number)
            and comment.get("body")=="/approve "+digest,"approval comment changed or missing")
    owner,meta,actual=parse_issue(issue)
    require(actual==digest,"issue content changed since approval; review the new digest")
    return owner,meta

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["check","submission","approve"])
    args=parser.parse_args()
    if args.command=="check":
        check_index()
        print("Registry integrity verified")
        return
    event=strict_json(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    if args.command=="submission":
        _,meta,digest=parse_issue(event["issue"])
        # A read-only syntax check; the submitter's URL is not fetched yet.
        print("Metadata validated; maintainer approval digest:",digest)
        summary=os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with open(summary,"a",encoding="utf-8") as out:
                out.write("Metadata syntax valid. Review license/source and the exact submission before commenting:\n\n`/approve "+digest+"`\n")
        return
    number,comment_id,digest=authorized_event(event)
    owner,meta=current_approval(number,comment_id,digest)
    index=check_index()
    new=candidate(index,owner,meta)
    if new is None:
        print("Already approved; no changes")
        return
    data=bounded_get(meta["source"],MAX_PACKAGE)
    verify_artifact(meta,data)
    require(current_approval(number,comment_id,digest)==(owner,meta),"approval changed during download")
    commit_candidate(index,new,data)
    print("Approved exactly reviewed digest:",digest)
if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        # Avoid echoing untrusted JSON/HTTP URLs, credentials, or workflow commands.
        print("Registry verification failed:",type(exc).__name__, file=sys.stderr)
        if isinstance(exc,ValueError):
            print(str(exc) if isinstance(exc.args[0],str) and len(str(exc))<160 and "\n" not in str(exc) else "invalid submission", file=sys.stderr)
        sys.exit(1)
