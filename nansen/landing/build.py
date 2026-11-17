"""Landing mockup build: injects self-hosted Manrope (base64 woff2, latin subsets) and the
product's own money facts into template.html -> index.html. Re-run whenever the data file
changes so the page can never disagree with the product (brief v2 §9.1)."""
import json
import re
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
tpl = (HERE / "template.html").read_text()

def font(w: int) -> str:
    b64 = (HERE / "fonts" / f"m{w}.b64").read_text().strip()
    return (f"@font-face{{font-family:'Manrope';font-style:normal;font-weight:{w};"
            f"font-display:swap;src:url(data:font/woff2;base64,{b64}) format('woff2')}}")

fonts = "\n".join(font(w) for w in (400, 600, 700))

d = json.loads((ROOT / "nansen" / "data" / "money_facts.json").read_text())
facts = {f["purpose"]: f for f in d["facts"] if f.get("effective", "") >= "2026-01-01"}
ba = facts["BLOCKED_ACCOUNT_STUDY"]
ua = facts["UNI_ASSIST_FEE"]

vals = {
    "{{FONTS}}": fonts,
    "{{BA_YEAR}}": f"{int(ba['amount']):,}",
    "{{BA_MONTH}}": f"{int(ba['monthly']):,}",
    "{{BA_SOURCE}}": ba["source"],
    "{{BA_CHECKED}}": ba["source_date"],
    "{{UA_CHECKED}}": ua["source_date"],
    "{{POLICY_VER}}": d["version"],
}
for k, v in vals.items():
    assert k in tpl, k
    tpl = tpl.replace(k, v)
assert "{{" not in tpl, "unrendered token"
(HERE / "index.html").write_text(tpl)
print("built", HERE / "index.html", len(tpl), "bytes")
