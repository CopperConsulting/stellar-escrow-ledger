import pathlib, re
docs=pathlib.Path("docs/index.html").read_text(); mkt=pathlib.Path("demo/marketplace/index.html").read_text()
def test_viewport(): assert 'width=device-width' in docs
def test_mobile_css(): assert "@media(max-width:640px)" in docs and "min-height:44px" in docs
def test_no_vue_hazard(): assert "unpkg" not in docs and 'href="app/"' in docs and "Vue 3" in docs  # Vue lives in docs/app/ (vendored); judge page has no CDN/mount
def test_no_personal_name():
    pat="|".join(["Der"+"ek","Will"+"iams"])
    assert not re.search(pat, docs+mkt)
def test_title_lang(): assert "Stellar Escrow" in docs and 'lang="en"' in docs
def test_nav_anchors():
 for a in ["how","market","contract","lifecycles","video","safety","run"]: assert f'href="#{a}"' in docs and f'id="{a}"' in docs
def test_a11y(): assert 'aria-live="polite"' in docs and 'aria-label="Sections"' in docs and ':focus-visible' in docs and 'aria-label="Demo video"' in docs
def test_error_state(): assert "live check is unavailable" in docs
def test_checkout_states():
 for w in ["deliver","release","disput","refund"]: assert w in mkt.lower()
def test_no_placeholder(): assert "lorem" not in (docs+mkt).lower() and "TODO" not in docs


# --- Expanded behavioral / structural coverage (Dec 29) ---
import json, subprocess, html.parser

class _P(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(); self.tags=[]; self.ids=[]; self.links=[]; self.buttons={}
    def handle_starttag(self,tag,attrs):
        a=dict(attrs); self.tags.append((tag,a))
        if "id" in a: self.ids.append(a["id"])
        if tag=="a": self.links.append(a.get("href",""))
        if tag=="button": self.buttons[a.get("id","")]=a
def _parse(s):
    p=_P(); p.feed(s); return p
DP=_parse(docs); MP=_parse(mkt)

def test_docs_unique_ids(): assert len(DP.ids)==len(set(DP.ids)), DP.ids
def test_mkt_unique_ids(): assert len(MP.ids)==len(set(MP.ids))
def test_docs_semantic_landmarks():
    tags=[t for t,_ in DP.tags]
    for t in ["header","nav","section","footer","table","video"]: assert t in tags
def test_docs_heading_order():
    hs=[int(t[1]) for t,_ in DP.tags if t in ("h1","h2","h3")]
    assert hs[0]==1 and hs.count(1)==1
def test_mkt_single_h1():
    assert [t for t,_ in MP.tags].count("h1")==1
def test_docs_meta_description():
    assert any(a.get("name")=="description" and "Soroban" in a.get("content","") for t,a in DP.tags if t=="meta")
def test_docs_charset_first():
    assert docs.index('charset="utf-8"') < docs.index("<title>")
def test_static_content_no_framework():
    # static content renders with no framework/CDN script at all
    assert "Stellar Escrow Ledger</h1>" in docs
    assert not re.search(r'<script[^>]+src="http', docs)
def test_page_structure_wraps_content():
    assert docs.index("<header>") < docs.index("</footer>") < docs.index("</body>")
def test_no_template_syntax_leak():
    assert "{{" not in docs and "v-if" not in docs  # no unrendered bindings
def test_mobile_breakpoints():
    assert "@media(max-width:760px)" in docs and "@media(max-width:640px)" in docs
    assert "grid-template-columns:1fr" in docs
def test_mobile_no_fixed_wide_layout():
    assert not re.search(r"(?<!max-)width:1080px",docs) and "max-width:1080px" in docs
    assert "overflow-x:auto" in docs  # tables/pre scroll, not page
def test_touch_targets():
    assert "nav a{min-height:44px" in docs and "button{min-height:44px}" in docs
def test_mkt_mobile_viewport_and_wrap():
    assert 'width=device-width,initial-scale=1' in mkt and "flex-wrap:wrap" in mkt
    assert "max-width:880px" in mkt
def test_a11y_live_region_and_status():
    assert 'role="status"' in docs and 'aria-live="polite"' in docs
def test_a11y_video_label_and_controls():
    v=[a for t,a in DP.tags if t=="video"][0]
    assert v.get("aria-label") and "controls" in v and v.get("src")=="demo.mp4"
def test_a11y_focus_visible():
    assert ":focus-visible{outline:3px" in docs
def test_a11y_state_machine_label():
    assert 'aria-label="State machine"' in docs
def test_nav_all_targets_exist_and_ordered():
    anchors=[l[1:] for l in DP.links if l.startswith("#")]
    assert anchors==["how","market","contract","lifecycles","video","safety","run"]
    for a in anchors: assert a in DP.ids
def test_external_links_https_only():
    ext=[l for l in DP.links if l.startswith("http")]
    assert ext and all(l.startswith("https://") for l in ext)
def test_explorer_hash_links_wellformed():
    tx=[l for l in DP.links if "/tx/" in l]
    assert len(tx)>=20
    for l in tx: assert re.fullmatch(r"https://stellar\.expert/explorer/testnet/tx/[0-9a-f]{64}",l),l
def test_live_badges_match_hash_links():
    badges=re.findall(r'data-hash="([0-9a-f]{64})"',docs)
    assert len(badges)>=20 and len(badges)==len(set(badges))
    for h in badges: assert f"/tx/{h}" in docs
def test_contract_ids_wellformed():
    ids=set(re.findall(r"\bC[A-Z2-7]{55}\b",docs))
    assert len(ids)>=3
def test_copy_button_wiring():
    assert 'id="copy-btn"' in docs and 'id="contract-id"' in docs
    assert "navigator.clipboard.writeText" in docs and "Copied" in docs
def test_live_check_fallback_paths():
    for s in ["Live check unavailable","recorded on-chain proof","AbortController","7000","catch(function(){return false;}"]:
        assert s in docs,s
def test_live_check_partial_and_full_states():
    assert "transactions verified just now" in docs and "the rest show recorded proof" in docs
def test_honest_scope_claims():
    for s in ["no Kleros integration","no UMA integration","testnet only; no mainnet funds","claims no client",
              "337","139 escrow","8 smart-account","12 ZK prover","94 frontend","18 IPFS","19 marketplace",
              "20 facilitator","11 carrier","5 x402-demo","11 smart-account-live",
              "CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2",
              "CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM","local-only","zero on-chain proof","not the current source","37 unique",
              "Horizon-verified 37/37","22 typed errors","AttestationRequired",
              "dispute(id, caller)","rule(id, caller, freelancer_bps)"]:
        assert s in docs,s
    readme=pathlib.Path("README.md").read_text(); sub=pathlib.Path("SUBMISSION-DRAFT.md").read_text()
    for text in (readme,sub):
        for s in ["337","139 escrow + 8 smart-account + 12 ZK prover + 94 frontend + 18 IPFS + 19 marketplace + 20 facilitator + 11 carrier + 5 x402-demo + 11 smart-account-live",
                  "CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2",
                  "CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM",
                  "local-only","zero on-chain proof","not the current source","37"]:
            assert s.lower() in " ".join(text.lower().split()),s
    assert "Typed errors (22)" in readme and "typed errors (22)" in sub
    assert pathlib.Path("HOSTING-DEC29.md").exists()
def test_mkt_honest_scope():
    for s in ["Local demo","No real merchant","simulated in your browser","Nothing here touches the network"]:
        assert s in mkt,s
def test_mkt_initial_button_states():
    for b in ["btnShip","btnRel0","btnDeliver","btnRel1","btnInspect","btnDispute","btnRule","btnRefund"]:
        assert "disabled" in MP.buttons[b],b
    assert "disabled" not in MP.buttons["btnFund"]
    assert "disabled" not in MP.buttons["btnReset"]
def test_mkt_all_buttons_have_handlers():
    for b in MP.buttons: assert f"$('{b}').onclick" in mkt,b
def test_mkt_amounts_sum_to_price():
    assert "const amt=[36,48,36]" in mkt and 36+48+36==120
    for a in ["Shipped · 36","Delivered · 48","accepted · 36"]: assert a in mkt
def test_mkt_contract_api_mapping():
    for fn in ["create_milestone_escrow","deliver_milestone","approve_milestone","claim_milestone","claim_with_zk_proof","dispute(id","rule(id","refund(id"]:
        assert fn in mkt,fn
def test_no_secrets_or_keys_in_frontend():
    assert not re.search(r"sk-[A-Za-z0-9]|BEGIN .*PRIVATE KEY|api[_-]?key\s*[:=]",docs+mkt,re.I)
def test_no_inline_event_handlers():
    assert not re.search(r"\sonclick=",docs+mkt)

_NODE_HARNESS = r"""
const fs=require('fs');
const html=fs.readFileSync(process.argv[1],'utf8');
const script=html.match(/<script>([\s\S]*?)<\/script>/)[1];
function el(id){const e={id,textContent:'',className:'',disabled:false,onclick:null,
  appendChild(c){this.children.push(c)},children:[]};Object.defineProperty(e,'innerHTML',{get(){return ''},set(v){if(v==='')e.children=[]}});return e}
const els={}; ['bBuyer','bEscrow','bSeller','bStatus','log','s0','s1','s2',
 'btnFund','btnShip','btnRel0','btnDeliver','btnRel1','btnInspect','btnDispute','btnRule','btnRefund','btnReset']
 .forEach(i=>els[i]=el(i));
global.document={getElementById:i=>els[i],createElement:()=>el('li')};
eval(script);
const out={};
const snap=()=>({buyer:+els.bBuyer.textContent,escrow:+els.bEscrow.textContent,
  seller:+els.bSeller.textContent,status:els.bStatus.textContent,
  disabled:Object.keys(els).filter(k=>k.startsWith('btn')&&els[k].disabled),
  log:els.log.children.length});
out.initial=snap();
els.btnFund.onclick(); out.funded=snap();
els.btnShip.onclick(); out.shipped=snap();
els.btnRel0.onclick(); out.rel0=snap();
els.btnDeliver.onclick(); els.btnRel1.onclick(); out.rel1=snap();
els.btnInspect.onclick(); out.complete=snap();
// dispute path
els.btnReset.onclick(); out.afterReset=snap();
els.btnFund.onclick(); els.btnShip.onclick(); els.btnDispute.onclick(); out.disputed=snap();
els.btnRule.onclick(); out.settled=snap();
// refund path
els.btnReset.onclick(); els.btnFund.onclick(); els.btnRefund.onclick(); out.refunded=snap();
// dispute after partial release: only unreleased locked
els.btnReset.onclick(); els.btnFund.onclick(); els.btnShip.onclick(); els.btnRel0.onclick();
els.btnDispute.onclick(); out.disputeAfterPartial=snap();
els.btnRule.onclick(); out.settledAfterPartial=snap();
console.log(JSON.stringify(out));
"""
def _run_mkt():
    r=subprocess.run(["node","-e",_NODE_HARNESS,"demo/marketplace/index.html"],
                     capture_output=True,text=True,timeout=30)
    assert r.returncode==0, r.stderr
    return json.loads(r.stdout)
M=_run_mkt()
def test_state_initial_cart():
    s=M["initial"]; assert (s["buyer"],s["escrow"],s["seller"],s["status"])==(120,0,0,"Cart")
def test_state_fund_locks_all():
    s=M["funded"]; assert (s["buyer"],s["escrow"],s["seller"],s["status"])==(0,120,0,"Funded")
    assert "btnFund" in s["disabled"] and "btnShip" not in s["disabled"] and "btnRefund" not in s["disabled"]
def test_state_ship_enables_release_and_dispute_only():
    s=M["shipped"]; assert "btnRel0" not in s["disabled"] and "btnDispute" not in s["disabled"]
    assert "btnRefund" in s["disabled"] and "btnDeliver" in s["disabled"]
def test_state_partial_release_36():
    s=M["rel0"]; assert (s["seller"],s["escrow"])==(36,84) and s["status"]=="Funded"
def test_state_second_release_48():
    s=M["rel1"]; assert (s["seller"],s["escrow"])==(84,36)
def test_state_complete_releases_120():
    s=M["complete"]; assert (s["seller"],s["escrow"],s["buyer"])==(120,0,0)
    assert s["status"]=="Released ✓" and "btnDispute" in s["disabled"]
def test_state_reset_restores_cart():
    s=M["afterReset"]; assert (s["buyer"],s["escrow"],s["seller"],s["status"],s["log"])==(120,0,0,"Cart",0)
def test_state_dispute_locks_exits():
    s=M["disputed"]; assert s["status"]=="Disputed" and s["escrow"]==120
    for b in ["btnRel0","btnRel1","btnInspect","btnDeliver","btnDispute"]: assert b in s["disabled"]
    assert "btnRule" not in s["disabled"]
def test_state_arbitrator_split_70_30():
    s=M["settled"]; assert (s["seller"],s["buyer"],s["escrow"],s["status"])==(84,36,0,"Settled")
def test_state_refund_returns_all():
    s=M["refunded"]; assert (s["buyer"],s["escrow"],s["seller"],s["status"])==(120,0,0,"Refunded")
def test_state_dispute_after_partial_locks_unreleased_only():
    s=M["disputeAfterPartial"]; assert s["seller"]==36 and s["escrow"]==84
def test_state_settle_after_partial_conserves_funds():
    s=M["settledAfterPartial"]
    assert s["escrow"]==0 and abs(s["seller"]+s["buyer"]-120)<1e-9
    assert abs(s["seller"]-(36+84*0.7))<1e-9 and abs(s["buyer"]-84*0.3)<1e-9
def test_state_conservation_every_step():
    for k,s in M.items():
        assert abs(s["buyer"]+s["escrow"]+s["seller"]-120)<1e-9,(k,s)
def test_state_log_grows_each_action():
    assert M["funded"]["log"]==1 and M["complete"]["log"]>=7
