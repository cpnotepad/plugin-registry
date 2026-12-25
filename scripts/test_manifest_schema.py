# SPDX-License-Identifier: MIT
"""Synthetic review fixtures; never execute guest code or contact the network."""
import unittest
import registry as r


def command(op="uppercase",i="selection",o="replace_selection",cid="alice-demo.run",**args):
    return {"id":cid,"name":"Run","action":{"op":op,**args},"input":i,"output":o}


def manifest(commands=None,permissions=None,**extra):
    return {"format":"notepadcp-plugin","id":"alice-demo","name":"Demo","version":"1.0.0",
            "permissions":permissions or ["commands"],"commands":commands or [command()],**extra}


def verify(d,min_app="0.3.6"):
    data=r.canon(d)
    r.verify_artifact({k:d[k] for k in ("id","name","version")}|{"size":len(data),"sha256":r.sha(data),"min_app":min_app},data)


def panel():
    return manifest([command(i="panel_state",o="status")],["commands","panels","panel_state"],
                    panels=[{"id":"main","label":"Panel","buttons":["alice-demo.run"],
                             "controls":[{"id":"text","label":"Text","type":"text","max_length":64,"default":"你好"},
                                         {"id":"flag","label":"Flag","type":"boolean","default":True},
                                         {"id":"choice","label":"Choice","type":"enum","options":[{"id":"a","label":"A"},{"id":"b","label":"B"}],"default":"a"},
                                         {"id":"count","label":"Count","type":"integer","min":-2,"max":2,"default":0}]}])


class SchemaTests(unittest.TestCase):
    def test_legacy_and_new_capabilities(self):
        verify(manifest(),"0.3.5")
        cases=[panel(),
               manifest([command("report_event_history",o="new_document")],["commands","events"],events=["document_new","document_read_only_changed"]),
               manifest([command(i="plugin_settings",o="new_document")],["commands","plugin_settings"],settings=[{"type":"boolean","id":"flag","label":"Flag","default":False}]),
               manifest([command(i="current_line",o="status")],["commands","document_context"]),
               manifest([command(i="picked_text",o="status")],["commands","file_import"]),
               manifest([command(o="save_text_file")],["commands","file_export"]),
               manifest([command(o="copy_text")],["commands","clipboard_write"]),
               manifest([command("find_matches",o="select_matches",pattern="x",mode="literal",scope="document",select="all")],["commands","document_search"]),
               manifest([command("replace_matches",o="preview_replace",pattern="x",replacement="y",mode="regex",scope="selection")],["commands","document_replace"]),
               manifest([command("edit_ranges",o="preview_edit",scope="selection",edits=[{"start":1,"end":2,"replacement":"中"}])],["commands","document_edit"]),
               manifest([command("wasm_edit_ranges",o="preview_edit",scope="selection",export="run")],["commands","document_edit"],wasm_hex="0061736d01000000")]
        for d in cases:
            with self.subTest(d=d):
                verify(d)
                with self.assertRaises(ValueError):verify(d,"0.3.5")

    def test_unknown_and_official_spoof(self):
        cases=[manifest(official=True),manifest(permissions=["commands","commands"]),manifest(permissions=["commands","network"]),
               manifest([command("unknown_network")]),manifest([command(url="https://invalid.example")]),
               manifest([command("builtin_transform")]),manifest([command("host_tool")]),
               manifest([command(i="document_metadata")],["commands","document_context"]),
               manifest([command("report_event_history",o="new_document")]),
               manifest(permissions=["commands","events"],events=["document_new","document_new"]),
               manifest(permissions=["commands","events"],events=["raw_file_read"])]
        spoof=manifest([command("host_tool",cid="cpnotepad-json-tools.tree")]);spoof.update(id="cpnotepad-json-tools",version="1.1.0")
        cases.append(spoof)
        for d in cases:
            with self.subTest(d=d),self.assertRaises(ValueError):verify(d)

    def test_panel_control_and_permission_boundary(self):
        cases=[]
        for change in (lambda d:d["panels"][0].update(buttons=["foreign.command"]),
                       lambda d:d["panels"][0].update(html="<script>ignored</script>"),
                       lambda d:d["panels"][0]["controls"][0].update(max_length=257),
                       lambda d:d["panels"][0]["controls"][1].update(default=1),
                       lambda d:d["panels"][0]["controls"][2].update(default="missing"),
                       lambda d:d["panels"][0]["controls"][3].update(default=10001),
                       lambda d:d["commands"][0].update(default_shortcut="Ctrl+Alt+U"),
                       lambda d:d["commands"][0].update(output="replace_selection"),
                       lambda d:d.update(panels=[])):
            d=panel();change(d);cases.append(d)
        for perm,c in (("file_export",command(o="save_text_file",cid="alice-demo.other")),
                       ("file_import",command(i="picked_text",o="status",cid="alice-demo.other")),
                       ("clipboard_write",command(o="copy_text",cid="alice-demo.other")),
                       ("document_edit",command("edit_ranges",o="preview_edit",cid="alice-demo.other",scope="selection",edits=[{"start":0,"end":1,"replacement":""}]))):
            d=panel();d["permissions"].append(perm);d["commands"].append(c);cases.append(d)
        for d in cases:
            with self.subTest(d=d),self.assertRaises(ValueError):verify(d)

    def test_invalid_settings_ranges_and_outputs(self):
        cases=[manifest([command(i="plugin_settings",o="status")]),
               manifest(permissions=["commands","plugin_settings"],settings=[{"type":"text","id":"text","label":"No","max_length":10}]),
               manifest([command("edit_ranges",o="preview_edit",scope="selection",edits=[{"start":2,"end":4,"replacement":""},{"start":3,"end":5,"replacement":""}])],["commands","document_edit"]),
               manifest([command("wasm_edit_ranges",o="preview_edit",scope="selection",export="ncp_reserved")],["commands","document_edit"],wasm_hex="0061736d01000000"),
               manifest([command(o="preview_edit")])]
        for d in cases:
            with self.subTest(d=d),self.assertRaises(ValueError):verify(d)
