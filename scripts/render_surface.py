#!/usr/bin/env python3
"""Render current demo-video slides (337 tests; ZK, attestation, smart-account policy, x402 local facilitator, marketplace mock, IPFS CID) + demo-page preview images with PIL.

These are rendered previews, NOT browser screenshots: headless Chromium
is policy-blocked in the build VM (Hatch WebGL domain policy), so the
page could not be captured from a real browser. The page itself
(docs/index.html) is the live artifact; previews mirror its content.
"""
import textwrap
from PIL import Image, ImageDraw, ImageFont

BG=(7,11,22); PANEL=(14,22,40); PANEL2=(18,30,54); LINE=(34,52,92)
TEXT=(238,243,255); MUTED=(169,184,216); ACCENT=(94,234,212); ACCENT2=(147,197,253); WARN=(251,191,36); OK=(52,211,153)
F="/usr/share/fonts/truetype/dejavu/"
def font(name,size): return ImageFont.truetype(F+name,size)
B=lambda s: font("DejaVuSans-Bold.ttf",s); R=lambda s: font("DejaVuSans.ttf",s); M=lambda s: font("DejaVuSansMono.ttf",s)

def canvas(w,h):
    im=Image.new("RGB",(w,h),BG); d=ImageDraw.Draw(im)
    d.ellipse([w-560,-460,w+260,180],fill=(10,20,44))
    d.ellipse([-320,-380,420,140],fill=(8,26,34))
    return im,d

def wrap(d,text,fnt,x,y,width,color=TEXT,lh=None):
    lh=lh or int(fnt.size*1.35)
    # wrap by pixel width
    words,lines,cur=text.split(),[],""
    for w in words:
        t=(cur+" "+w).strip()
        if d.textlength(t,font=fnt)>width and cur: lines.append(cur); cur=w
        else: cur=t
    if cur: lines.append(cur)
    for ln in lines: d.text((x,y),ln,font=fnt,fill=color); y+=lh
    return y

def card(d,x,y,w,h,title,body,ts=26,bs=21):
    d.rounded_rectangle([x,y,x+w,y+h],18,fill=PANEL,outline=LINE,width=2)
    yy=wrap(d,title,B(ts),x+24,y+20,w-48)
    wrap(d,body,R(bs),x+24,yy+8,w-48,MUTED)
def badge(d,x,y,text):
    f=B(19); w=int(d.textlength(text,font=f))+34
    d.rounded_rectangle([x,y,x+w,y+42],21,fill=PANEL2,outline=LINE,width=2)
    d.text((x+17,y+9),text,font=f,fill=TEXT); return x+w+12
def eyebrow(d,x,y,text="STELLAR HACKS: FULL ORBIT · SOROBAN · TESTNET"):
    d.text((x,y),text,font=B(19),fill=ACCENT)
def hashline(d,x,y,label,h,color=ACCENT2):
    d.text((x,y),label,font=R(21),fill=MUTED)
    d.text((x+330,y+1),h[:16]+"…"+h[-8:],font=M(21),fill=color); return y+38
def footer(d,w,h,text="Contract CAAIMBF7…AYJXIB · testnet · verify hashes at stellar.expert/explorer/testnet"):
    d.text((64,h-48),text,font=R(18),fill=MUTED)

# ---------------- video slides 1280x720 ----------------
def slide_title():
    im,d=canvas(1280,720); eyebrow(d,64,70)
    wrap(d,"Stellar Escrow Ledger",B(72),64,110,1150)
    wrap(d,"Buyer-seller delivery escrow for online shopping: the buyer funds delivery stages, the seller proves delivery, each stage releases — or a named arbitrator splits it.",R(30),64,300,1080,MUTED,42)
    x=64
    for b in ["Live on Stellar testnet","337 tests","ZK acceptance code","XLM + USDC","x402-style gate"]: x=badge(d,x,520,b)
    footer(d,1280,720); return im
def slide_problem():
    im,d=canvas(1280,720); eyebrow(d,64,60,"THE TRUST SEAM")
    wrap(d,"Buyer pays. Seller ships.",B(52),64,100,1150)
    card(d,64,210,560,300,"Buyer will not pay before delivery","Paying up front for goods that never arrive, or arrive wrong, is how online shoppers get burned.",28,23)
    card(d,656,210,560,300,"Seller will not ship into silence","Ship, deliver, then face non-payment or a chargeback? Bank escrow is priced for large platforms, so small orders eat the risk.",28,23)
    wrap(d,"One all-or-nothing payment turns a dispute over one delivery stage into a hostage situation over the whole order.",R(27),64,560,1150,WARN,38)
    return im
def slide_milestones():
    im,d=canvas(1280,720); eyebrow(d,64,60,"MILESTONE PARTIAL RELEASE · PROVEN ON TESTNET")
    wrap(d,"Stages release independently",B(52),64,100,1150)
    wrap(d,"Escrow 0: 0.6 + 0.4 XLM. Approve milestone 0 and the mid-state reads back 6,000,000 / 10,000,000 stroops released, still Delivered. Approve milestone 1 → Released.",R(27),64,185,1150,MUTED,38)
    y=330
    y=hashline(d,64,y,"create milestones","1d6fee913b2338cb6b8d6578ec941215b134ab47b2acbf57b779014d9ca37028")
    y=hashline(d,64,y,"approve milestone 0","5e9636b552a096299a9390e17dfab8b6cd940a7f805692a695954760b1a099f5")
    y=hashline(d,64,y,"approve milestone 1","74a91042a866149561235994d3960299184635042413eb147d94b7d4497c72b4")
    wrap(d,"Accepted stages are final — a later dispute can never claw them back.",R(26),64,y+30,1150,ACCENT)
    footer(d,1280,720); return im
def slide_dispute():
    im,d=canvas(1280,720); eyebrow(d,64,60,"DISPUTE + ARBITRATOR SPLIT · PROVEN ON TESTNET")
    wrap(d,"Dispute one stage only",B(52),64,100,1150)
    wrap(d,"Escrow 1: 1 XLM disputed. Approve-while-disputed was rejected on-chain (InvalidState) — every exit locks except the named arbitrator's ruling: 7000 bps → Settled, 0.7 / 0.3 XLM.",R(27),64,185,1150,MUTED,38)
    y=360
    y=hashline(d,64,y,"dispute (lock)","558c772ca0461305e207c90baa0a4e24e3a7e560a1bca9700f09b2110cd1ad46")
    y=hashline(d,64,y,"arbitrator rule 70/30","22105d6651d2550c697e7f49756748acd5847cf3d23d4605909e5544e11c0c40")
    wrap(d,"Non-arbitrator ruling and splits over 100% revert; funds stay locked.",R(26),64,y+30,1150,ACCENT)
    footer(d,1280,720); return im
def slide_challenge():
    im,d=canvas(1280,720); eyebrow(d,64,60,"OPTIMISTIC CHALLENGE WINDOW · PROVEN ON TESTNET")
    wrap(d,"Silence cannot strand the seller",B(52),64,100,1150)
    wrap(d,"Escrow 2: 45-second review window. Claim inside the window was rejected on-chain (ChallengeWindowOpen). Unchallenged after the window, the seller claimed without the buyer → Released.",R(27),64,185,1150,MUTED,38)
    y=360
    y=hashline(d,64,y,"deliver evidence hash","a745855ab77e9dc9e81a4c4ca48ffe6c099ef2b66212df2982da512ff5d336eb")
    y=hashline(d,64,y,"claim after window","f1c9b93eceb6c43349813c9f72ddba408d994702f7be340072aa763ed4a7e87e")
    wrap(d,"The window is the buyer's review period; disputing inside it locks the balance for arbitration.",R(26),64,y+30,1150,ACCENT)
    footer(d,1280,720); return im
def slide_usdc():
    im,d=canvas(1280,720); eyebrow(d,64,60,"USDC + X402 GATE · MARKETPLACE MOCK · IPFS CID")
    wrap(d,"Fixed price, legible to both sides",B(52),64,100,1150)
    wrap(d,"Escrow 3: 2.5 + 2.5 USDC proven on testnet. Evidence endpoint: 402 → pay 0.10 USDC → Horizon-verified 200; replay rejected. Local facilitator proof + marketplace checkout mock + IPFS CID evidence (pin-dependent) — hosted facilitator / marketplace integration NOT claimed.",R(27),64,185,1150,MUTED,38)
    y=370
    y=hashline(d,64,y,"create USDC milestones","635de0113d871fa7d2fec67453167edc060d4f20448740a47f72a3b8303f9523")
    y=hashline(d,64,y,"approve milestone 1","b3b896ebe0bde6346e5891cf90cd126ce1624e086b309ab7f3ed3c436e3232cf")
    y=hashline(d,64,y,"x402 gate payment","c9284a1e511b75275d997368bc77eb0683a73d9c609a559bf6dceb93b3e7fa3f")
    wrap(d,"Honest labels: local facilitator proof only; carrier adapter is a mock.",R(24),64,y+24,1150,WARN)
    footer(d,1280,720); return im
def slide_safety():
    im,d=canvas(1280,720); eyebrow(d,64,60,"FAIL-CLOSED BY TEST")
    wrap(d,"337 tests, negative controls included",B(52),64,100,1150)
    items=["139 escrow contract tests","8 smart-account tests + 11 live-evidence tests","12 ZK prover tests","142 Python tests (7 suites)","Tampered / replayed ZK proof — rejected","Forged/replayed attestation — rejected","Double pay / dispute-after-release — rejected","Role auth via Soroban require_auth"]
    y=200
    for i,it in enumerate(items):
        x=64 if i<4 else 660; yy=y+(i%4)*86
        d.rounded_rectangle([x,yy,x+556,yy+68],14,fill=PANEL,outline=LINE,width=2)
        d.text((x+22,yy+18),it,font=R(22),fill=TEXT)
    wrap(d,"Typed errors and typed events: the whole lifecycle is auditable by transaction hash.",R(26),64,580,1150,ACCENT)
    return im
def slide_verify():
    im,d=canvas(1280,720); eyebrow(d,64,60,"VERIFY IT IN ONE MINUTE")
    wrap(d,"Every claim above is a hash",B(52),64,100,1150)
    y=200
    y=hashline(d,64,y,"v2 contract","CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB")
    y=hashline(d,64,y,"deploy tx","abcca203e485a0cbf927dcc56d079090caf229cc18815e89c669a86b098ac702")
    wrap(d,"Judge page (vanilla JS, mobile) re-verifies transactions live from Horizon. Smart account CCB75GBU…44HEM __check_auth proven live (session approve + rejections); attestation live, demo oracle. Reproduce: cargo test · python3 scripts/zk_demo.py",R(27),64,y+36,1150,MUTED,38)
    wrap(d,"Honest scope: testnet only; ZK setup single-party; smart-account + attestation proven live on testnet (ephemeral session / demo oracle); previous cut IPFS gateway-verified, this narrated cut pin pending; no client/marketplace/carrier integration claimed.",R(25),64,520,1150,WARN,36)
    footer(d,1280,720); return im

def slide_smart():
    im,d=canvas(1280,720); eyebrow(d,64,60,"SMART-ACCOUNT SESSION POLICY \u00b7 PROVEN LIVE ON TESTNET")
    wrap(d,"Approve-only session key",B(52),64,100,1150)
    wrap(d,"Smart account CCB75GBU\u202644HEM: an ephemeral session key approved a milestone live, while dispute, policy change, use-cap exhaustion, and expiry were all rejected on-chain in __check_auth. 18/18 steps behaved; original policy restored.",R(27),64,185,1150,MUTED,38)
    y=370
    y=hashline(d,64,y,"session approve m0","0cab154cd3be0f1231d921d3178ff2f286d7bc5bdfccf84c80aa558a89690504")
    y=hashline(d,64,y,"session dispute REJECTED","44395f0617f8d58bb6b7b17735cd113ef75f30f45aefe37dcddda0360b6f9672")
    y=hashline(d,64,y,"cap exhausted REJECTED","d94f11312e7a828c1e9b5664c47fd17d898d547499e5d1ffe681afbbb4b1a0b1")
    y=hashline(d,64,y,"expired session REJECTED","2519a3efeaa7c1f4ddc79c78100e6bf224debb8d6acff521357757c089f0086c")
    wrap(d,"Honest label: ephemeral session key, not a passkey; owner paid fees, authorization differed.",R(24),64,y+24,1150,WARN)
    footer(d,1280,720); return im
def slide_attest():
    im,d=canvas(1280,720); eyebrow(d,64,60,"DELIVERY ATTESTATION + IPFS CID \u00b7 PROVEN LIVE ON TESTNET")
    wrap(d,"Oracle attests, forgeries fail",B(52),64,100,1150)
    wrap(d,"On contract CD4LP4ME\u2026VB a buyer-registered demo oracle attested both milestones; forged, stale, and replayed attestations were rejected in live simulation. The previous silent cut\u2019s sha256 ff733dfc\u2026937e7 = CID bafkreih7\u2026jx44 was bound on-chain as tracking_hash and gateway-verified; this narrated cut\u2019s sha/CID are in docs/VIDEO-AUDIT.md, pin pending.",R(26),64,185,1150,MUTED,37)
    y=400
    y=hashline(d,64,y,"enable attestation","58e9a1e3870a5db15f6294ba5920c79755ae903eb3bea016ef498315545a0205")
    y=hashline(d,64,y,"attest milestone 0","912b2e4757475dbdf50d782749913fb0864caaea9a142a69cdb60e419ac019b4")
    y=hashline(d,64,y,"attest milestone 1","e2b2e3089832a2155058c97938375b875cbc49dddc9f772946a6aaa289130054")
    y=hashline(d,64,y,"attested m0 pays","17a09aa2ed5259b894c95b6e91fe5a1c5fb3cb7eccc36cd4a7e030b2e9035887")
    footer(d,1280,720); return im

SLIDES=[slide_title,slide_problem,slide_milestones,slide_dispute,slide_challenge,slide_usdc,slide_smart,slide_attest,slide_safety,slide_verify]

# ---------------- page previews 1440x1000 ----------------
def preview_hero():
    im,d=canvas(1440,1000); eyebrow(d,64,56)
    wrap(d,"Stellar Escrow Ledger",B(76),64,96,1300)
    wrap(d,"Buyer-seller delivery escrow for online shopping, without the handshake. The buyer funds delivery-stage milestones in XLM or USDC, the seller submits a deliverable hash per stage, and each milestone releases on approval, by ZK acceptance code, or optimistically after a challenge window if the buyer goes silent.",R(28),64,205,1260,MUTED,40)
    x,y=64,400
    for b in ["● Live on Stellar testnet","337 tests incl. negative controls","ZK acceptance code","XLM + USDC milestones","x402-style payment gate","MIT"]:
        w=int(d.textlength(b,font=B(19)))+34
        if x+w>1376: x=64; y+=56
        x=badge(d,x,y,b)
    d.rounded_rectangle([64,y+76,1376,y+150],16,fill=PANEL,outline=LINE,width=2)
    d.ellipse([92,y+102,114,y+124],fill=OK)
    d.text((134,y+96),"Live check: every transaction below is re-read from Horizon testnet in your browser",font=B(23),fill=TEXT)
    cards=[("1 · Buyer funds stages","create_milestone_escrow(...) moves XLM or USDC into the contract, naming an arbitrator and a challenge window."),
           ("2 · Seller delivers","deliver_milestone(id, n, hash) records proof-of-delivery evidence and starts the review window."),
           ("3 · Stages release","approve_milestone pays one stage — or claim_milestone after the window passes unchallenged."),
           ("4 · Dispute or reclaim","dispute locks the unreleased balance; the arbitrator rules a bps split. No delivery: refund.")]
    for i,(t,b) in enumerate(cards): card(d,64+i*333,640,313,270,t,b,24,20)
    return im
def preview_market():
    im,d=canvas(1440,1000); eyebrow(d,64,56,"MARKET FIT")
    wrap(d,"Built for online shopping and deliveries",B(58),64,96,1300)
    wrap(d,"Online sales have a trust seam on every order — the buyer will not pay before the goods arrive as described; the seller will not ship into non-payment, silence, or chargebacks. This contract secures that buyer-to-seller payment leg, stage by stage. It claims no client, marketplace integration, award, or past performance.",R(27),64,185,1280,MUTED,39)
    cards=[("Buyer funds stages","Milestones mirror delivery stages (shipped / delivered / accepted) and release independently — one disputed stage never holds the whole job hostage."),
           ("Seller proves delivery, buyer accepts in ZK","A deliverable hash is timestamped on-chain per milestone, and the buyer's acceptance code is proven in zero knowledge — never revealed on-chain."),
           ("Silence cannot strand the seller","The challenge window is the buyer's review period. Unchallenged delivery becomes claimable; a dispute locks only the unreleased balance."),
           ("Fixed price, legible","USDC milestones keep amounts readable; no delivery by the deadline refunds the buyer.")]
    for i,(t,b) in enumerate(cards):
        card(d,64+(i%2)*664,470+(i//2)*250,648,220,t,b,27,22)
    return im
def preview_lifecycles():
    im,d=canvas(1440,1000); eyebrow(d,64,56,"ON-CHAIN PROOF")
    wrap(d,"Every path, proven on testnet",B(58),64,96,1300)
    rows=[("Milestone partial release 0.6+0.4 XLM","approve m0 5e9636b5…99f5 → Released"),
          ("Dispute + arbitrator 70/30 split","rule 22105d66…0c40 → Settled"),
          ("Optimistic challenge window 45s","claim f1c9b93e…87e → Released"),
          ("USDC milestones 2.5+2.5","approve m1 b3b896eb…32cf → 5 USDC"),
          ("x402-style evidence gate","pay c9284a1e…fa3f → 200, replay rejected"),
          ("v1 approve / refund / timelock exits","all proven on the original contract")]
    y=200
    for t,b in rows:
        d.rounded_rectangle([64,y,1376,y+104],16,fill=PANEL,outline=LINE,width=2)
        d.text((92,y+16),t,font=B(27),fill=TEXT); d.text((92,y+56),b,font=M(22),fill=ACCENT2); y+=124
    return im
def preview_safety():
    im,d=canvas(1440,1000); eyebrow(d,64,56,"CODE QUALITY")
    wrap(d,"Fail-closed by test — 337 tests",B(58),64,96,1300)
    items=["139 escrow + 8 smart-account tests","12 ZK prover tests","142 Python tests","Tampered/replayed ZK proof — rejected","Forged/replayed attestation — rejected","Double pay — rejected","Exits locked while disputed","Wrong-role calls — require_auth rejects"]
    for i,it in enumerate(items):
        x=64+(i%2)*664; y=210+(i//2)*150
        d.rounded_rectangle([x,y,x+648,y+124],16,fill=PANEL,outline=LINE,width=2)
        wrap(d,it,R(26),x+28,y+24,592)
    wrap(d,"Typed errors, typed events, backward-compatible v1 API. Patterns cited honestly: Kleros-style arbitration and UMA-style optimistic window as inspiration, no integrations claimed.",R(25),64,850,1280,MUTED,36)
    return im

if __name__=="__main__":
    import os,sys
    os.makedirs("/tmp/slides",exist_ok=True)
    for i,s in enumerate(SLIDES): s().save(f"/tmp/slides/{i:02d}.png")
    os.makedirs("docs/screenshots",exist_ok=True)
    preview_hero().save("docs/screenshots/01-hero.png")
    preview_lifecycles().save("docs/screenshots/02-lifecycles.png")
    preview_safety().save("docs/screenshots/03-contract-safety.png")
    preview_market().save("docs/screenshots/04-market-fit.png")
    print("slides+previews rendered")
