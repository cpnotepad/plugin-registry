#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate inert submissions and mirror exactly a maintainer-approved artifact."""
import argparse
import base64
import hashlib
import json
import os
import re
import stat
import sys
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, HTTPRedirectHandler, build_opener
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
REPO = "cpnotepad/plugin-registry"
OWNER = "cpnotepad"
OWNER_ID = 370992673
MAX_PACKAGE = 256 * 1024
MAX_INDEX = 1024 * 1024
MAX_ENTRIES = 512
MAX_API = 4 * 1024 * 1024
MAX_SIDECAR = 16 * 1024
MAX_LICENSE = 128 * 1024
MAX_RELEASE_ASSETS = 64
MAX_DISCOVERY_JSON = 16
GIT_SHA = re.compile(r"[0-9a-f]{40}")
ASSET_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.json")
BOT_ID = 41898282
REPORT = re.compile(r"<!-- notepadcp-review-v2 generation=([0-9]+) input=([a-f0-9]{64}) digest=([a-f0-9]{64}|none) -->")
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
    if isinstance(data,bytes):data=data.decode("utf-8")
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
    return isinstance(s, str) and bool(s.strip()) and len(s.encode("utf-8")) <= limit and not any(ord(c) < 32 or 127 <= ord(c) <= 159 or 0x202a <= ord(c) <= 0x202e or 0x2066 <= ord(c) <= 0x2069 for c in s)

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
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)/releases/download/(v?[0-9.]+)/([A-Za-z0-9._-]+\.json)", url)
    require(match and match[1].lower() == owner.lower() and PROJECT.fullmatch(match[2]) and match[3].removeprefix("v") == meta["version"] and ASSET_NAME.fullmatch(match[4]), "source must be the contributor's exact GitHub Release JSON URL")
    return meta

FORM_FIELDS = ("GitHub repository", "Release tag", "Plugin JSON filename")

def stable_tag(tag):
    require(isinstance(tag,str) and len(tag)<=40,"use a stable release tag such as v1.0.0")
    version(tag.removeprefix("v"))
    return tag

def repository_name(value):
    require(isinstance(value,str) and len(value)<=170,"invalid GitHub repository")
    match=re.fullmatch(r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)/?",value)
    require(match and LOGIN.fullmatch(match[1]) and PROJECT.fullmatch(match[2]),"enter a public github.com/owner/repository URL")
    return match[1]+"/"+match[2]

def parse_issue(issue):
    require(isinstance(issue,dict) and issue.get("state")=="open" and not issue.get("pull_request"),"not an open plugin submission")
    require(any(isinstance(x,dict) and x.get("name")=="plugin-submission" for x in issue.get("labels",[])),"not a plugin submission form")
    number=issue.get("number");user=issue.get("user",{});owner=user.get("login");uid=user.get("id")
    require(type(number) is int and 0<number<=2**31 and isinstance(owner,str) and LOGIN.fullmatch(owner)
            and type(uid) is int and uid>0 and user.get("type")=="User","invalid contributor identity")
    body=issue.get("body") or ""
    require(isinstance(body,str) and len(body.encode("utf-8"))<=4096,"invalid form body")
    parts=re.split(r"(?m)^### ([^\n]+)\n",body.replace("\r\n","\n"))
    fields=tuple(parts[1::2])
    require(not parts[0].strip() and fields and fields[0]==FORM_FIELDS[0]
            and fields==tuple(k for k in FORM_FIELDS if k in fields),"use the plugin submission form with only its three fields")
    values=dict(zip(fields,(x.strip() for x in parts[2::2])))
    repo=repository_name(values["GitHub repository"])
    require(repo.split("/")[0].lower()==owner.lower(),"submit a repository owned by your own GitHub login")
    def optional(key):
        value=values.get(key,"")
        return None if value in ("","_No response_") else value
    tag=optional("Release tag");asset=optional("Plugin JSON filename")
    if tag is not None:stable_tag(tag)
    require(asset is None or ASSET_NAME.fullmatch(asset),"enter a single JSON asset filename, not a path or URL")
    return {"number":number,"owner":owner.lower(),"owner_id":uid,"repo":repo.lower(),"tag":tag,"asset":asset,
            "input_sha256":sha(body.replace("\r\n","\n").encode("utf-8"))}

class Redirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        parts=urlsplit(newurl)
        require(req.full_url.startswith("https://github.com/") and parts.scheme=="https"
                and parts.hostname in ("release-assets.githubusercontent.com","objects.githubusercontent.com")
                and parts.port in (None,443) and not parts.username and not parts.password and not parts.fragment,
                "unexpected HTTPS redirect")
        return super().redirect_request(req,fp,code,msg,headers,newurl)

def request_bytes(url,limit,*,api=False,method="GET",body=None):
    parsed=urlsplit(url)
    allowed="api.github.com" if api else "github.com"
    require(parsed.scheme=="https" and parsed.hostname==allowed and parsed.port in (None,443)
            and not parsed.username and not parsed.password and not parsed.fragment,"unexpected request target")
    require(api or method=="GET","assets are read-only")
    request=Request(url,method=method,data=canon(body) if body is not None else None,
                    headers={"User-Agent":"NotepadCP-Plugin-Registry","Accept":"application/vnd.github+json" if api else "application/octet-stream",
                             "Accept-Encoding":"identity","X-GitHub-Api-Version":"2022-11-28"})
    if api:
        token=os.environ.get("GH_TOKEN");require(token,"missing workflow token")
        request.add_unredirected_header("Authorization","Bearer "+token)
        if body is not None:request.add_header("Content-Type","application/json")
    with build_opener(Redirect()).open(request,timeout=20) as response:
        require(response.status in (200,201) and response.headers.get("Content-Encoding","identity")=="identity","unexpected HTTP response")
        length=response.headers.get("Content-Length")
        require(length is None or (length.isdigit() and int(length)<=limit),"oversized response")
        data=response.read(limit+1)
    require(0<len(data)<=limit,"response length exceeds limit")
    return data

def public_api(repo,path="",limit=MAX_API):
    # All paths are constructed below from validated owner/repository names,
    # numeric IDs, stable version tags, or 40-hex Git object pins.
    require(repository_name("https://github.com/"+repo)==repo,"invalid API repository")
    url="https://api.github.com/repos/"+repo+("/"+path if path else "")
    return strict_json(request_bytes(url,limit,api=True))

def api(path,method="GET",body=None,limit=MAX_API):
    # Only the registry's own issue/comment endpoints may receive writes.
    if method!="GET":
        require(re.fullmatch(r"issues/[1-9][0-9]*/comments|issues/comments/[1-9][0-9]*|issues/[1-9][0-9]*",path),"invalid registry write endpoint")
    return strict_json(request_bytes("https://api.github.com/repos/"+REPO+"/"+path,limit,api=True,method=method,body=body))

def public_repository(sub):
    repo=public_api(sub["repo"])
    owner=repo.get("owner",{})
    require(repo.get("private") is False and repo.get("visibility")=="public","repository must stay public")
    name=repo.get("full_name")
    require(isinstance(name,str) and name.lower()==sub["repo"] and repository_name("https://github.com/"+name)==name
            and owner.get("login","").lower()==sub["owner"] and owner.get("id")==sub["owner_id"]
            and owner.get("type")=="User" and type(repo.get("id")) is int and repo["id"]>0,"repository ownership changed or does not match submitter")
    return repo

def pinned_commit(repo,tag):
    ref=public_api(repo,"git/ref/tags/"+stable_tag(tag))
    require(ref.get("ref")=="refs/tags/"+tag,"release tag reference changed")
    obj=ref.get("object",{})
    for _ in range(5):
        commit=obj.get("sha","")
        require(isinstance(commit,str) and GIT_SHA.fullmatch(commit),"invalid Git object pin")
        if obj.get("type")=="commit":return commit
        require(obj.get("type")=="tag","release tag does not resolve to a commit")
        obj=public_api(repo,"git/tags/"+commit).get("object",{})
    raise ValueError("release tag cannot be resolved")

def release_details(repo,requested):
    release=public_api(repo,"releases/tags/"+stable_tag(requested) if requested else "releases/latest")
    tag=stable_tag(release.get("tag_name"))
    require((requested is None or requested==tag) and release.get("draft") is False and release.get("prerelease") is False
            and type(release.get("id")) is int and release["id"]>0 and bool(release.get("published_at"))
            and release.get("html_url")=="https://github.com/"+repo+"/releases/tag/"+tag,"choose a published stable release")
    assets=release.get("assets")
    require(isinstance(assets,list) and 0<len(assets)<=MAX_RELEASE_ASSETS and all(isinstance(a,dict) for a in assets),"release has no assets or exceeds discovery limit")
    names=[a.get("name") for a in assets]
    require(all(isinstance(n,str) for n in names) and len(set(names))==len(names),"release asset names are ambiguous")
    return release,tag,assets

def download_asset(repo,tag,asset,limit):
    name=asset.get("name")
    require(isinstance(name,str) and ASSET_NAME.fullmatch(name) and asset.get("state")=="uploaded"
            and type(asset.get("id")) is int and asset["id"]>0 and type(asset.get("size")) is int and 0<asset["size"]<=limit,"invalid or oversized JSON release asset")
    url="https://github.com/"+repo+"/releases/download/"+tag+"/"+name
    require(asset.get("browser_download_url")==url,"release asset URL changed")
    data=request_bytes(url,limit)
    digest=sha(data);expected=asset.get("digest")
    require(len(data)==asset["size"] and (expected is None or expected=="sha256:"+digest),"release asset size or GitHub SHA-256 mismatch")
    return data,{"asset_id":asset["id"],"filename":name,"sha256":digest,"size":len(data),"github_digest":expected}

def discover_manifest(repo,tag,assets,requested):
    if requested:
        choices=[a for a in assets if a.get("name")==requested]
        require(len(choices)==1,"specified JSON asset was not found in this release")
    else:
        choices=[a for a in assets if ASSET_NAME.fullmatch(a["name"]) and not a["name"].endswith(".marketplace.json") and a["name"]!="notepadcp-marketplace.json"
                 and type(a.get("size")) is int and 0<a["size"]<=MAX_PACKAGE]
        require(len(choices)<=MAX_DISCOVERY_JSON,"too many JSON assets; specify the plugin JSON filename")
    found=[]
    for asset in choices:
        data,pin=download_asset(repo,tag,asset,MAX_PACKAGE)
        try: manifest=strict_json(data)
        except (ValueError,UnicodeError):
            if requested:raise ValueError("specified asset is not valid UTF-8 JSON")
            continue
        if not isinstance(manifest,dict) or manifest.get("format")!="notepadcp-plugin":
            if requested:raise ValueError("specified JSON is not a portable NotepadCP plugin")
            continue
        required={k:manifest.get(k) for k in ("id","name","version")}
        require(all(isinstance(v,str) for v in required.values()),"plugin manifest lacks ID, name or version")
        verify_artifact(required|{"size":len(data),"sha256":sha(data)},data)
        found.append((asset,manifest,data,pin))
    require(found,"no valid portable plugin JSON asset found (ZIP/DLL are not supported)")
    require(len(found)==1,"multiple valid plugin JSON assets; edit the issue and specify the filename")
    return found[0]

def sidecar_metadata(repo,tag,commit,assets,pid):
    # A release sidecar makes unchanged plugin manifests usable; alternatively
    # use a fixed file in the exact source commit, never an arbitrary URL.
    expected=pid+".marketplace.json"
    entry=next((a for a in assets if a.get("name")==expected),None)
    if entry:
        data,pin=download_asset(repo,tag,entry,MAX_SIDECAR)
        location={"release_asset":pin}
    else:
        try: file=public_api(repo,"contents/notepadcp-marketplace.json?ref="+commit)
        except HTTPError as e:
            if e.code==404:
                raise ValueError("add plugin-id.marketplace.json release asset or notepadcp-marketplace.json to the tagged source with SDK, min_app and platforms")
            raise
        require(file.get("type")=="file" and file.get("path")=="notepadcp-marketplace.json"
                and file.get("encoding")=="base64" and type(file.get("size")) is int and 0<file["size"]<=MAX_SIDECAR
                and isinstance(file.get("content"),str),"invalid marketplace metadata file at tagged source")
        raw="".join(file["content"].splitlines())
        data=base64.b64decode(raw,validate=True)
        blob=hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()
        require(len(data)==file["size"] and blob==file.get("sha"),"source metadata Git blob mismatch")
        location={"source_file":"notepadcp-marketplace.json","blob":blob,"sha256":sha(data)}
    validate=strict_json(data)
    required={"schema","id","sdk","min_app","platforms"}
    allowed=required|{"max_app_exclusive","description","license"}
    require(isinstance(validate,dict) and required<=validate.keys()<=allowed and type(validate["schema"]) is int and validate["schema"]==1 and validate["id"]==pid,"marketplace metadata needs matching id, schema 1, sdk, min_app and platforms; no self-appointed official field")
    return validate,location

def asset_identity(asset):
    return tuple(asset.get(key) for key in ("id","name","size","state","digest","browser_download_url","created_at","updated_at"))

def resolve(sub):
    repo=public_repository(sub)
    name=repo["full_name"]
    release,tag,assets=release_details(name,sub["tag"])
    commit=pinned_commit(name,tag)
    asset,manifest,data,asset_pin=discover_manifest(name,tag,assets,sub["asset"])
    pid=manifest["id"]
    require(IDENT.fullmatch(pid) and pid.startswith(sub["owner"]+"-") and not pid.startswith(("notepadcp-","user-language-")),"plugin id must start with your GitHub login plus hyphen")
    require(manifest["version"]==tag.removeprefix("v"),"manifest version must equal the exact stable release tag")
    try: license_info=public_api(name,"license?ref="+commit)
    except HTTPError as e:
        if e.code==404:raise ValueError("add a recognized license file to the tagged source")
        raise
    license_id=(license_info.get("license") or {}).get("spdx_id")
    require(isinstance(license_id,str) and license_id in LICENSES and isinstance(license_info.get("sha"),str) and GIT_SHA.fullmatch(license_info["sha"]),"tagged source needs a recognized supported SPDX license")
    require(license_info.get("type")=="file" and license_info.get("encoding")=="base64" and type(license_info.get("size")) is int
            and 0<license_info["size"]<=MAX_LICENSE and isinstance(license_info.get("content"),str),"tagged license file cannot be verified")
    license_bytes=base64.b64decode("".join(license_info["content"].splitlines()),validate=True)
    license_blob=hashlib.sha1(b"blob "+str(len(license_bytes)).encode()+b"\0"+license_bytes).hexdigest()
    require(len(license_bytes)==license_info["size"] and license_blob==license_info["sha"],"license file Git blob mismatch")
    sidecar,metadata_pin=sidecar_metadata(name,tag,commit,assets,pid)
    require(sidecar.get("license",license_id)==license_id,"declared license disagrees with the tagged source license")
    description=sidecar.get("description",repo.get("description"))
    require(label(description,500),"provide a short repository description or marketplace metadata description")
    meta={"id":pid,"name":manifest["name"],"description":description,"version":manifest["version"],"license":license_id,
          "sdk":sidecar["sdk"],"min_app":sidecar["min_app"],"max_app_exclusive":sidecar.get("max_app_exclusive"),
          "platforms":sorted(sidecar["platforms"]) if isinstance(sidecar["platforms"],list) and all(isinstance(p,str) for p in sidecar["platforms"]) else sidecar["platforms"],
          "source":"https://github.com/"+name+"/releases/download/"+tag+"/"+asset["name"],"sha256":asset_pin["sha256"],"size":asset_pin["size"]}
    validate_metadata(meta,sub["owner"])
    verify_artifact(meta,data)
    # Verify ownership/public visibility again after downloads, and ensure a
    # moved tag or replaced release asset cannot be accepted under an old pin.
    again=public_repository(sub)
    require(again["id"]==repo["id"] and again["full_name"]==name,"source ownership changed")
    latest,live_tag,live_assets=release_details(name,sub["tag"])
    require(live_tag==tag and latest["id"]==release["id"] and pinned_commit(name,tag)==commit
            and any(asset_identity(a)==asset_identity(asset) for a in live_assets),"release tag or asset changed during inspection; retry")
    if "release_asset" in metadata_pin:
        side_asset=next(a for a in assets if a["id"]==metadata_pin["release_asset"]["asset_id"])
        require(any(asset_identity(a)==asset_identity(side_asset) for a in live_assets),"marketplace metadata asset changed during inspection")
    pin={"repository_id":repo["id"],"owner_id":sub["owner_id"],"release_id":release["id"],"tag":tag,"commit":commit,
         "asset":asset_pin,"license_blob":license_blob,"license_sha256":sha(license_bytes),"license_size":len(license_bytes),"marketplace_metadata":metadata_pin}
    payload={"schema":2,"submission":sub,"metadata":meta,"pin":pin,"permissions":manifest["permissions"],"contains_wasm":"wasm_hex" in manifest}
    return payload,data,license_bytes

def generation():
    value=os.environ.get("GITHUB_RUN_ID","")
    require(re.fullmatch(r"[1-9][0-9]{0,19}",value),"missing review generation")
    return value

def approval_digest(payload,gen):
    return sha(canon({"generation":gen,"candidate":payload}))

def bot_comment(number):
    reports=[]
    issue_url="https://api.github.com/repos/"+REPO+"/issues/"+str(number)
    for page in range(1,7):
        comments=api(f"issues/{number}/comments?per_page=50&page={page}")
        require(isinstance(comments,list),"invalid issue comments")
        for comment in comments:
            user=comment.get("user",{})
            text=comment.get("body") or ""
            match=REPORT.match(text) if isinstance(text,str) else None
            if (user.get("id")==BOT_ID and user.get("login")=="github-actions[bot]" and user.get("type")=="Bot"
                and comment.get("issue_url")==issue_url and type(comment.get("id")) is int and comment["id"]>0 and match):
                reports.append((comment,match.groups()))
        if len(comments)<50:break
    else:raise ValueError("too many issue comments; ask a maintainer for review")
    require(len(reports)<=1,"multiple bot reports; maintainer must resolve")
    return reports[0] if reports else None

def safe_block(value):
    # No user-controlled mentions, fenced blocks, HTML or Actions commands.
    return json.dumps(value,indent=2,ensure_ascii=False,sort_keys=True).replace("`","\\u0060").replace("@","\\u0040").replace("<","\\u003c").replace(">","\\u003e")

def report_body(payload,gen):
    digest=approval_digest(payload,gen)
    sub=payload["submission"];meta=payload["metadata"];pin=payload["pin"]
    visible={"plugin":meta["name"],"id":meta["id"],"publisher":sub["owner"],"version":meta["version"],
             "description":meta["description"],"license":meta["license"],"SDK":meta["sdk"],
             "min_app":meta["min_app"],"max_app_exclusive":meta["max_app_exclusive"],"platforms":meta["platforms"],
             "source":meta["source"],"sha256":meta["sha256"],"bytes":meta["size"],"source_commit":pin["commit"],
             "release_id":pin["release_id"],"release_tag":pin["tag"],"asset_id":pin["asset"]["asset_id"],
             "permissions":payload["permissions"],"contains_wasm":payload["contains_wasm"]}
    return (f"<!-- notepadcp-review-v2 generation={gen} input={sub['input_sha256']} digest={digest} -->\n"
            "## Plugin review / 插件审核\n\nMetadata and exact artifact verified; **not yet approved or published**.\n\n"
            "```json\n"+safe_block(visible)+"\n```\n\n"
            "Review the source, license, and actual capabilities. The bot never executes this plugin.\n\n"
            "Owner approval (copy this exact comment):\n\n`/approve "+digest+"`\n\n"
            "Editing the issue or moving/replacing the release changes the reviewed digest.\n")

def upsert_report(number,body):
    previous=bot_comment(number)
    if previous:
        comment,_=previous
        if comment["body"]!=body:api(f"issues/comments/{comment['id']}","PATCH",{"body":body})
    else:api(f"issues/{number}/comments","POST",{"body":body})

def problem_message(exc):
    if isinstance(exc,HTTPError):return f"GitHub API/download returned HTTP {exc.code}. Check the public repository, published release, asset, license and rate limit."
    if isinstance(exc,URLError):return "GitHub HTTPS request failed. Retry after the network recovers."
    if isinstance(exc,ValueError):
        # Only our fixed validation messages are rendered; JSON decoder reasons
        # or data-dependent exception strings are not returned.
        message=str(exc)
        if re.fullmatch(r"[A-Za-z0-9 .,:;_<>/+-]{1,240}",message) and not isinstance(exc,json.JSONDecodeError):
            return message
    return "Invalid or unavailable release data. Check the published JSON, license and marketplace metadata."

def review_issue(number,check_existing=True):
    issue=api(f"issues/{number}")
    if issue.get("state")!="open" or not any(x.get("name")=="plugin-submission" for x in issue.get("labels",[]) if isinstance(x,dict)):
        return
    gen=generation()
    raw_input=issue.get("body") or ""
    inp=sha(raw_input.replace("\r\n","\n").encode("utf-8")) if isinstance(raw_input,str) else sha(b"")
    try:
        sub=parse_issue(issue)
        payload,_,_=resolve(sub)
        if check_existing:
            index=check_index()
            check_previous(index,payload)
            candidate(index,sub["owner"],payload["metadata"])
        body=report_body(payload,gen)
    except (ValueError,HTTPError,URLError,KeyError,TypeError,UnicodeError,RecursionError,AttributeError) as exc:
        body=(f"<!-- notepadcp-review-v2 generation={gen} input={inp} digest=none -->\n"
              "## Plugin review / 需要补充信息\n\n"+safe_block({"problem":problem_message(exc)})+"\n\n"
              "No approval digest was issued. Fix the repository/release or edit the form to retry.\n")
    # Do not publish a report for a submission edited during the fetch.
    now=api(f"issues/{number}")
    require((now.get("body") or "")==raw_input and now.get("state")=="open" and any(x.get("name")=="plugin-submission" for x in now.get("labels",[]) if isinstance(x,dict)),"issue changed while preparing review")
    upsert_report(number,body)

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

def provenance_path(entry):
    return ROOT / "provenance" / entry["id"] / (entry["version"] + ".json")
def license_path(entry):
    return ROOT / "licenses" / entry["id"] / (entry["version"] + ".txt")

def preserved_provenance(entry):
    path=provenance_path(entry)
    if not path.exists():return None
    require(not path.parent.is_symlink() and not path.parent.parent.is_symlink(),"symlink provenance directory")
    record=strict_json(read_regular(path,32*1024))
    require(isinstance(record,dict) and set(record)=={"generation","digest","candidate"},"invalid provenance receipt")
    payload=record["candidate"]
    require(approval_digest(payload,record["generation"])==record["digest"]
            and payload["metadata"]=={k:entry[k] for k in FIELDS}
            and payload["pin"]["asset"]["sha256"]==entry["sha256"],"registry provenance mismatch")
    if record["generation"].startswith("owner-release:"):
        sub=payload["submission"];pin=payload["pin"]
        require(sub.get("kind")=="owner-release" and sub.get("owner")==OWNER
                and sub.get("owner_id")==OWNER_ID and pin.get("owner_id")==OWNER_ID
                and entry["owner"]==OWNER and entry["official"] is True
                and record["generation"]==f"owner-release:{pin['repository_id']}:{pin['release_id']}",
                "invalid first-party provenance")
    notice=license_path(entry)
    require(not notice.parent.is_symlink() and not notice.parent.parent.is_symlink(),"symlink license directory")
    license_bytes=read_regular(notice,MAX_LICENSE)
    require(len(license_bytes)==payload["pin"]["license_size"] and sha(license_bytes)==payload["pin"]["license_sha256"],"mirrored license mismatch")
    return record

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
        preserved_provenance(entry)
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

def commit_candidate(index, entry, data, provenance=None,license_bytes=None):
    verify_artifact(entry,data)
    path=artifact_path(entry)
    path.parent.mkdir(parents=True,exist_ok=True)
    require(not path.parent.is_symlink() and not path.parent.parent.is_symlink(),"symlink artifact directory")
    # The versioned artifact is write-once; never replace bytes for an old version.
    with path.open("xb") as stream:
        stream.write(data)
    if provenance is not None:
        pin=provenance["candidate"]["pin"]
        require(isinstance(license_bytes,bytes) and len(license_bytes)==pin["license_size"] and sha(license_bytes)==pin["license_sha256"],"license bytes mismatch")
        notice=license_path(entry);notice.parent.mkdir(parents=True,exist_ok=True)
        require(not notice.parent.is_symlink() and not notice.parent.parent.is_symlink(),"symlink license directory")
        with notice.open("xb") as stream:stream.write(license_bytes)
        receipt=provenance_path(entry)
        receipt.parent.mkdir(parents=True,exist_ok=True)
        require(not receipt.parent.is_symlink() and not receipt.parent.parent.is_symlink(),"symlink provenance directory")
        with receipt.open("xb") as stream:stream.write(canon(provenance)+b"\n")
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

def live_approval(number,comment_id,digest):
    issue=api(f"issues/{number}")
    comment=api(f"issues/comments/{comment_id}")
    require(issue["number"]==number and comment["id"]==comment_id and comment.get("user",{}).get("login")==OWNER
            and comment.get("issue_url")=="https://api.github.com/repos/"+REPO+"/issues/"+str(number)
            and comment.get("body")=="/approve "+digest,"approval comment changed or missing")
    sub=parse_issue(issue)
    report=bot_comment(number)
    require(report is not None,"no official bot review found")
    _,(gen,input_digest,actual)=report
    require(actual==digest and input_digest==sub["input_sha256"],"approval is stale; use the latest bot review digest")
    return sub,gen

def current_approval(number,comment_id,digest):
    sub,gen=live_approval(number,comment_id,digest)
    payload,data,license_bytes=resolve(sub)
    require(approval_digest(payload,gen)==digest,"release or source metadata changed; use the new review digest")
    require(live_approval(number,comment_id,digest)==(sub,gen),"issue or bot report changed during verification")
    return payload,data,license_bytes,gen

def check_previous(index,payload):
    old=next((p for p in index["plugins"] if p["id"]==payload["metadata"]["id"]),None)
    if old is not None:
        previous=preserved_provenance(old)
        require(previous is not None,"existing plugin requires maintainer provenance migration")
        old_pin=previous["candidate"]["pin"]
        pin=payload["pin"]
        require(pin["repository_id"]==old_pin["repository_id"] and pin["owner_id"]==old_pin["owner_id"],"source repository identity changed")
        if old["version"]==payload["metadata"]["version"]:
            require(previous["candidate"]["pin"]==pin and previous["candidate"]["metadata"]==payload["metadata"],"same-version release pin changed")

def prepare_approval(event,receipt):
    number,cid,digest=authorized_event(event)
    try:
        payload,data,license_bytes,gen=current_approval(number,cid,digest)
        index=check_index()
        check_previous(index,payload)
        entry=candidate(index,payload["submission"]["owner"],payload["metadata"])
        record={"generation":gen,"digest":digest,"candidate":payload}
        if entry is not None:
            commit_candidate(index,entry,data,record,license_bytes)
        receipt.write_bytes(canon({"number":number,"comment_id":cid,"digest":digest,"generation":gen,"candidate":payload})+b"\n")
        print("Approved exact digest:",digest)
    except (ValueError,HTTPError,URLError,KeyError,TypeError,UnicodeError,RecursionError,AttributeError) as exc:
        # Stale issues/assets must produce a fresh report, not merge old bytes.
        review_issue(number)
        raise exc

def checked_receipt(path,event):
    record=strict_json(read_regular(path,64*1024))
    number,cid,digest=authorized_event(event)
    require(record["number"]==number and record["comment_id"]==cid and record["digest"]==digest
            and approval_digest(record["candidate"],record["generation"])==digest,"review receipt changed")
    return record

def guard(event,receipt):
    record=checked_receipt(receipt,event)
    payload,_,_,gen=current_approval(record["number"],record["comment_id"],record["digest"])
    require(payload==record["candidate"] and gen==record["generation"],"candidate changed before merge")

def finalize(event,receipt):
    record=checked_receipt(receipt,event)
    commit=os.environ.get("REGISTRY_COMMIT","")
    require(GIT_SHA.fullmatch(commit),"invalid merge commit")
    ref=api("git/ref/heads/main")
    require(ref.get("object",{}).get("sha")==commit,"registry commit has not been verified on remote main")
    entry=next((x for x in check_index()["plugins"] if x["id"]==record["candidate"]["metadata"]["id"]),None)
    require(entry and {k:entry[k] for k in FIELDS}==record["candidate"]["metadata"] and entry["status"]=="active","merged registry metadata mismatch")
    pinned=preserved_provenance(entry)
    require(pinned and pinned["candidate"]["pin"]==record["candidate"]["pin"],"merged provenance mismatch")
    sub,gen=live_approval(record["number"],record["comment_id"],record["digest"])
    require(sub==record["candidate"]["submission"] and gen==record["generation"],"submission changed after merge; not closing issue")
    report=bot_comment(record["number"])
    require(report is not None,"official review comment missing")
    body=(f"<!-- notepadcp-review-v2 generation={gen} input={sub['input_sha256']} digest={record['digest']} -->\n"
          "## Approved and merged / 审核通过并合并\n\n"
          + safe_block({"plugin":entry["id"],"version":entry["version"],"sha256":entry["sha256"]})
          + f"\n\nRegistry commit: https://github.com/{REPO}/commit/{commit}\n\nThe exact reviewed manifest is now in the registry.\n")
    api(f"issues/comments/{report[0]['id']}","PATCH",{"body":body})
    require(parse_issue(api(f"issues/{record['number']}"))==sub,"issue edited before closure; keep it open")
    api(f"issues/{record['number']}","PATCH",{"state":"closed","state_reason":"completed"})
    print("Approved submission comment updated and issue closed:",record["number"])

def owner_release(repo_url, tag, asset):
    """Explicit maintainer-only first-party releases, never fabricated issues."""
    owner = strict_json(request_bytes("https://api.github.com/user", MAX_API, api=True))
    require(owner.get("login")==OWNER and owner.get("id")==OWNER_ID and owner.get("type")=="User",
            "first-party publication requires the registry owner account")
    registry = public_api(REPO)
    require(registry.get("owner",{}).get("id")==OWNER_ID and registry.get("owner",{}).get("login")==OWNER
            and registry.get("private") is False and registry.get("permissions",{}).get("admin") is True,
            "registry ownership or publication permission changed")
    name = repository_name(repo_url).lower()
    require(name.split("/")[0]==OWNER and name!=REPO, "only a separate first-party plugin repository may be published")
    stable_tag(tag)
    require(isinstance(asset,str) and ASSET_NAME.fullmatch(asset), "specify the exact published JSON filename")
    sub={"kind":"owner-release","owner":OWNER,"owner_id":OWNER_ID,"repo":name,"tag":tag,"asset":asset}
    payload,data,notice=resolve(sub)
    # Read back the exact immutable candidate immediately before changing the index.
    repeated,again,again_notice=resolve(sub)
    require(payload==repeated and data==again and notice==again_notice,"published first-party release changed during verification")
    pin=payload["pin"]
    gen=f"owner-release:{pin['repository_id']}:{pin['release_id']}"
    digest=approval_digest(payload,gen)
    record={"generation":gen,"digest":digest,"candidate":payload}
    index=check_index()
    check_previous(index,payload)
    entry=candidate(index,OWNER,payload["metadata"])
    if entry is not None:
        commit_candidate(index,entry,data,record,notice)
    else:
        existing=next(x for x in index["plugins"] if x["id"]==payload["metadata"]["id"])
        require(preserved_provenance(existing)==record,"existing release provenance differs; do not replace it")
    print("First-party release verified:",payload["metadata"]["id"],payload["metadata"]["version"],digest)

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["check","submission","approve","guard","finalize","owner-release"])
    parser.add_argument("--receipt",type=Path)
    parser.add_argument("--repo")
    parser.add_argument("--tag")
    parser.add_argument("--asset")
    args=parser.parse_args()
    if args.command=="check":
        check_index();print("Registry integrity verified");return
    if args.command=="owner-release":
        require(args.repo and args.tag and args.asset,"specify the exact first-party repository, tag and asset")
        owner_release(args.repo,args.tag,args.asset);return
    event=strict_json(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes())
    require(os.environ.get("GITHUB_REPOSITORY")==REPO and os.environ.get("GITHUB_REF")=="refs/heads/main","unexpected workflow repository or ref")
    if args.command=="submission":
        number=event.get("issue",{}).get("number")
        require(type(number) is int and number>0 and event.get("action") in ("opened","edited","reopened","labeled"),"unexpected submission event")
        review_issue(number);return
    require(args.receipt is not None,"approval receipt path required")
    if args.command=="approve":prepare_approval(event,args.receipt)
    elif args.command=="guard":
        try:guard(event,args.receipt)
        except (ValueError,HTTPError,URLError,KeyError,TypeError,UnicodeError,RecursionError,AttributeError):
            review_issue(event["issue"]["number"],check_existing=False);raise
    elif args.command=="finalize":finalize(event,args.receipt)

if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        print("Registry verification failed:",problem_message(exc),file=sys.stderr)
        sys.exit(1)
