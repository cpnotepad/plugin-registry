# SPDX-License-Identifier: MIT
"""Inert SDK 1 structural review. Never interprets commands, regex or Wasm."""
import re
import unicodedata

ID = re.compile(r"[a-z][a-z0-9._-]{0,63}")
SETTING_ID = re.compile(r"[a-z][a-z0-9_-]{0,47}")
EVENTS = {"document_new","document_opened","document_activated","document_saved","document_changed",
          "document_closed","document_selection_changed","document_language_changed","document_dirty_changed",
          "document_read_only_changed"}
CONTEXT = {"current_line","selection_or_document","document_metadata"}
INPUTS = CONTEXT | {"selection","plugin_settings","picked_text","panel_state"}
OUTPUTS = {"replace_selection","new_document","status","save_text_file","copy_text","select_matches","preview_replace","preview_edit"}
SCOPES = ("document","selection","from_caret")
NEW = {"events","panels","panel_state","plugin_settings","document_context","file_import","file_export",
       "clipboard_write","document_search","document_replace","document_edit"}
# Exact host-review pin; neither developer name nor claimed official status grants native tools.
NATIVE_JSON_1_1 = "95125f7e0e213f8d8f848ad30e90041d58c94453ede9e3bbc049c6829d87a7f9"
NATIVE_SOURCE = "https://github.com/cpnotepad/plugin-json-tools/releases/download/v1.1.0/cpnotepad-json-tools.json"


def require(ok, message):
    if not ok: raise ValueError(message)


def fields(obj, required, optional=()):
    require(isinstance(obj,dict) and set(required)<=set(obj)<=set(required)|set(optional),"unknown or missing manifest fields")


def ident(value, regex=ID):
    return isinstance(value,str) and bool(regex.fullmatch(value))


def visible(value, count=64, limit=None):
    return (isinstance(value,str) and bool(value.strip()) and len(value)<=count
            and (limit is None or len(value.encode("utf-8"))<=limit)
            and not any(unicodedata.category(c)=="Cc" or ord(c) in {0xad,0x34f,0x61c,0x180e,0xfeff}
                        or 0x200b<=ord(c)<=0x200f or 0x2028<=ord(c)<=0x202e or 0x2060<=ord(c)<=0x206f
                        or 0xfff9<=ord(c)<=0xfffb or 0xe0000<=ord(c)<=0xe007f for c in value))


def integer(value, a,b):
    return type(value) is int and a<=value<=b


def text(value, limit, nonul=False):
    return isinstance(value,str) and len(value.encode("utf-8"))<=limit and (not nonul or "\0" not in value)


def bounded(value, limit):
    require(isinstance(value,list) and len(value)<=limit,"invalid contribution collection")
    return value


def controls(specs,panel):
    ids,labels=set(),set()
    regex=ID if panel else SETTING_ID
    for spec in bounded(specs,8):
        common={"id","label","type"}
        fields(spec,common,{"default","min","max","options","max_length"})
        key,label,kind=spec["id"],spec["label"],spec["type"]
        require(ident(key,regex) and visible(label,limit=None if panel else 100) and
                key not in ids and label.strip() not in labels,"invalid or duplicate typed control")
        ids.add(key);labels.add(label.strip())
        if kind=="text" and panel:
            fields(spec,common|{"max_length"},{"default"})
            default=spec.get("default","")
            require(integer(spec["max_length"],1,256) and isinstance(default,str) and
                    len(default)<=spec["max_length"] and not any(unicodedata.category(c)=="Cc" for c in default),"bad text control")
        elif kind=="boolean":
            fields(spec,common|{"default"})
            require(type(spec["default"]) is bool,"bad boolean default")
        elif kind=="integer":
            fields(spec,common|{"min","max","default"})
            require(integer(spec["min"],-10000,10000) and integer(spec["max"],-10000,10000) and
                    integer(spec["default"],spec["min"],spec["max"]),"bad integer range/default")
        elif kind=="enum":
            fields(spec,common|{"options","default"})
            keys,names=set(),set()
            for option in bounded(spec["options"],12):
                fields(option,{"id","label"})
                k,l=option["id"],option["label"]
                require(ident(k,regex) and visible(l,limit=None if panel else 100) and k not in keys and l.strip() not in names,"bad enum option")
                keys.add(k);names.add(l.strip())
            require(isinstance(spec["default"],str) and spec["default"] in keys,"bad enum default")
        else: raise ValueError("unknown typed control")


def action_shape(action,native):
    require(isinstance(action,dict) and isinstance(action.get("op"),str),"invalid action")
    op=action["op"]
    if op in {"uppercase","lowercase","title_case","dedupe_lines","json_pretty","json_compact","json_sort_keys",
              "report_event_summary","report_event_history"}:
        fields(action,{"op"})
    elif op in {"host_tool","builtin_transform"}:
        require(native and op=="host_tool","native action requires exact reviewed first-party bytes")
        fields(action,{"op"})
    elif op=="wrap":
        fields(action,{"op","before","after"})
        require(text(action["before"],16384) and text(action["after"],16384) and
                len((action["before"]+action["after"]).encode("utf-8"))<=16384,"bad affix")
    elif op=="insert_snippet":
        fields(action,{"op","text"});require(text(action["text"],16384),"bad snippet")
    elif op=="number_lines":
        fields(action,{"op"},{"start"});require(integer(action.get("start",1),0,999999),"bad line number")
    elif op=="sort_lines":
        fields(action,{"op"},{"descending"});require(type(action.get("descending",False)) is bool,"bad sort option")
    elif op in {"find_matches","replace_matches"}:
        fields(action,{"op","pattern","mode","scope","select" if op=="find_matches" else "replacement"},{"case_sensitive"})
        require(text(action["pattern"],1024) and action["pattern"] and action["mode"] in ("literal","regex") and
                action["scope"] in SCOPES and type(action.get("case_sensitive",True)) is bool,"bad search action")
        require(action["select"] in ("next","all") if op=="find_matches" else text(action["replacement"],16384,True),"bad search result")
    elif op in {"wasm","wasm_edit_ranges"}:
        fields(action,{"op","export"}|({"scope"} if op=="wasm_edit_ranges" else set()))
        require(isinstance(action["export"],str) and re.fullmatch(r"[a-zA-Z0-9_]{1,64}",action["export"]) and
                not action["export"].startswith("ncp_"),"bad Wasm export")
        if op=="wasm_edit_ranges":require(action["scope"] in SCOPES,"bad edit scope")
    elif op=="edit_ranges":
        fields(action,{"op","scope","edits"})
        ranges=bounded(action["edits"],128)
        require(ranges and action["scope"] in SCOPES,"bad edit declaration")
        prev=None;total=0
        for edit in ranges:
            fields(edit,{"start","end","replacement"})
            a,b,r=edit["start"],edit["end"],edit["replacement"]
            require(integer(a,0,262144) and integer(b,a,262144) and text(r,1048576,True),"bad edit range")
            total+=len(r.encode("utf-8"))
            require(total<=1048576 and (prev is None or prev[1]<a or (prev[1]==a and prev[0]<prev[1] and a<b)),"overlapping edits or budget exceeded")
            prev=(a,b)
    else:raise ValueError("unknown command action")
    return op


def verify(manifest,meta):
    fields(manifest,{"format","id","name","version","permissions"},{"themes","languages","commands","events","panels","settings","wasm_hex"})
    pid=manifest["id"]
    require(ident(pid),"bad plugin ID")
    native=pid=="cpnotepad-json-tools" and manifest["version"]=="1.1.0" and meta["sha256"]==NATIVE_JSON_1_1
    if native and "source" in meta: require(meta["source"]==NATIVE_SOURCE,"noncanonical first-party source")
    required=set()
    for field,permission,cap in (("themes","themes",32),("languages","syntax",64),("commands","commands",32),
                                  ("panels","panels",2),("settings","plugin_settings",8)):
        values=bounded(manifest.get(field,[]),cap)
        require(all(isinstance(x,dict) for x in values),"invalid contribution collection")
        if values:required.add(permission)
    events=bounded(manifest.get("events",[]),10)
    require(all(isinstance(e,str) and e in EVENTS for e in events) and len(set(events))==len(events),"bad events")
    if events:required.add("events")
    controls(manifest.get("settings",[]),False)
    cmds={};toolbars=menus=0;uses_wasm=False
    special={"find_matches":("select_matches","document_search"),"replace_matches":("preview_replace","document_replace"),
             "edit_ranges":("preview_edit","document_edit"),"wasm_edit_ranges":("preview_edit","document_edit")}
    for c in manifest.get("commands",[]):
        fields(c,{"id","name","action"},{"input","output","toolbar","context_menu","default_shortcut"})
        cid=c["id"];name=c["name"]
        require(ident(cid) and cid not in cmds and isinstance(name,str) and name.strip() and len(name.encode("utf-8"))<=100 and
                not any(unicodedata.category(x)=="Cc" for x in name),"bad command identity")
        i,o,m=c.get("input","selection"),c.get("output","replace_selection"),c.get("context_menu","none")
        require(isinstance(i,str) and i in INPUTS and isinstance(o,str) and o in OUTPUTS and m in ("none","editor","selection"),"unknown command input/output/menu")
        op=action_shape(c["action"],native)
        uses_wasm |= op in {"wasm","wasm_edit_ranges"}
        if i in CONTEXT:required.add("document_context")
        if i=="picked_text":required.add("file_import")
        if i=="panel_state":required.add("panel_state")
        if i=="plugin_settings":require(manifest.get("settings"),"settings input without settings")
        if o=="save_text_file":required.add("file_export")
        if o=="copy_text":required.add("clipboard_write")
        if op in special:
            output,permission=special[op];required.add(permission)
            require(o==output and i=="selection","special command input/output mismatch")
        elif o in {x[0] for x in special.values()}:raise ValueError("special output requires matching action")
        if i!="selection":require(o in ("status","new_document"),"non-selection input requires read-only output")
        if i!="selection" or o in ("status","save_text_file","copy_text"):
            require(op not in {"host_tool","builtin_transform","report_event_summary","report_event_history"},"special input/output requires pure action")
        if op in {"report_event_summary","report_event_history"}:require(events and o=="new_document","event report needs subscription and new doc")
        if "toolbar" in c or m!="none" or o=="preview_edit" or op=="host_tool":
            require(cid.startswith(pid+".") and len(cid)>len(pid)+1,"command must be namespaced")
        if "toolbar" in c:
            toolbars+=1;t=c["toolbar"];fields(t,set(),{"label","light","dark"})
            require(visible(t.get("label",name),limit=100) and ("light" in t or "dark" in t),"bad toolbar")
            for k in ("light","dark"):
                if k in t:
                    rows=bounded(t[k],16)
                    require(len(rows)==16 and all(isinstance(x,str) and re.fullmatch(r"[0-9a-fA-F]{1,4}",x) for x in rows) and
                            any(int(x,16) for x in rows),"bad toolbar bitmap")
        if m!="none" or o=="preview_edit":
            if m!="none":menus+=1
            require(visible(name,limit=100) and visible(manifest["name"],limit=100),"bad contextual label")
        key=c.get("default_shortcut")
        require(key is None or (isinstance(key,str) and 1<=len(key)<=52 and key.isascii() and all(32<=ord(x)<127 for x in key)),"bad shortcut")
        if i=="panel_state":require("toolbar" not in c and m=="none" and key is None,"panel state requires panel button")
        cmds[cid]=(i,o,name)
    require(toolbars<=4 and menus<=4,"too many toolbar/menu items")
    panel_ids=set();assigned=set()
    for p in manifest.get("panels",[]):
        fields(p,{"id","label","buttons"},{"description","controls"})
        desc=p.get("description","")
        require(ident(p["id"]) and p["id"] not in panel_ids and visible(p["label"]) and visible(manifest["name"]) and
                (desc=="" or visible(desc,240)),"bad panel")
        panel_ids.add(p["id"]);specs=p.get("controls",[]);controls(specs,True)
        buttons=bounded(p["buttons"],6)
        require(buttons and all(isinstance(b,str) and b.startswith(pid+".") and len(b)>len(pid)+1 and b in cmds and
                visible(cmds[b][2]) for b in buttons) and len(set(buttons))==len(buttons),"bad panel button reference")
        state={b for b in buttons if cmds[b][0]=="panel_state"}
        require(bool(state)==bool(specs) and assigned.isdisjoint(state),"panel state/control ownership mismatch")
        assigned.update(state)
    require(assigned=={c for c,(i,_,_) in cmds.items() if i=="panel_state"},"unassigned panel state command")
    perms=manifest["permissions"]
    require(isinstance(perms,list) and all(isinstance(p,str) for p in perms) and required and len(perms)==len(required) and
            set(perms)==required,"permissions do not match contributions")
    if (required&NEW or native) and "min_app" in meta:
        require(tuple(map(int,meta["min_app"].split(".")))>=(0,3,6),"new capability requires 0.3.6")
    if "file_export" in required:require(not required&{"document_context","plugin_settings","panel_state"},"file export incompatible")
    if "file_import" in required:
        require(not required&{"file_export","clipboard_write","document_context","plugin_settings","document_search",
                             "document_replace","document_edit","panel_state"},"file import incompatible")
    for permission,output in (("clipboard_write","copy_text"),("document_edit","preview_edit")):
        if permission in required:require(required<={permission,"commands","themes","syntax"} and
                all(i=="selection" and o==output for i,o,_ in cmds.values()),"isolated capability required")
    wasm=manifest.get("wasm_hex")
    require((not uses_wasm and "wasm_hex" not in manifest) or (uses_wasm and isinstance(wasm,str) and
            16<=len(wasm)<=131072 and len(wasm)%2==0 and re.fullmatch(r"[0-9a-fA-F]+",wasm) and
            wasm[:16].lower()=="0061736d01000000"),"invalid Wasm metadata")
