# Demo video audit — narrated cut, 2026-12-29

Regenerated `demo.mp4` + `docs/demo.mp4` (identical copies) via
`python3 scripts/make_demo_video.py`: 10 PIL slides
(`scripts/render_surface.py`) timed to per-slide narration clips
`demo/narration/00..09.mp3` (text: `docs/video-narration.txt`, +0.6s pad/slide).

## New cut (this file's subject)

- Duration 104.83s, 1280x720, h264 + AAC narration
  (volumedetect mean -22.7 dB, max -1.2 dB; previous cut was silent, -91 dB)
- Bytes: 2,583,521
- sha256: `9d286a52882f2d51ceab93674fc0c26cba777aad271719ff679d793e29d05d7d`
- CIDv1 raw (computed locally, `demo/ipfs_evidence.py:cidv1_raw`):
  `bafkreie5fbvffcbpfvi45k4tm5h4bqtmxj3xvljhc4m76z45pe7ctuc5pu`
- **Pin status: NOT pinned, NOT gateway-verified.** No pin/retrieval claim
  for this cut until a pinner confirms and a gateway fetch matches sha256.

## Previous silent cut (what on-chain/IPFS evidence binds)

- 60s, 727,821 bytes, sha256
  `ff733dfcdc06f339c6cfd22a48f10d73099a252f036c247529da28edcfe937e7`,
  CID `bafkreih7om67zxag6m44nt6sfjepcdltbgncklydnqshkko2fdw472jx44` —
  bound on-chain as attestation `tracking_hash`
  (`docs/attestation-testnet-evidence.json`,
  `docs/stellar-demo-evidence-manifest.json`) and gateway-verified
  2026-12-29 via gateway.pinata.cloud. Those records describe the
  **previous** cut, not the narrated one. The attestation slide says so
  on screen. Re-binding/re-pinning the narrated cut is a separate lane.

## Frame-by-frame claim audit (mid-slide frames extracted + viewed)

Old cut defects found and fixed: silent track; "290 tests"; smart-account
auth + attestation labeled "unexercised" (both since proven live);
dispute-slide title wrapped over body text.

| # | Slide | On-screen hashes (truncated in frame) | Source verified |
|---|-------|----------------------------------------|-----------------|
| 0 | Title, 337 tests, live testnet | contract CAAIMBF7…AYJXIB footer | README/index |
| 1 | Trust seam (problem, no chain claim) | — | — |
| 2 | Milestones 0.6+0.4 XLM | 1d6fee91…, 5e9636b5…, 74a91042… | README + index |
| 3 | Dispute + 70/30 arbitrator split | 558c772c…, 22105d66… | README + index |
| 4 | Challenge window 45s | a745855a…, f1c9b93e… | README + index |
| 5 | USDC + x402 gate, local facilitator label | 635de011…, b3b896eb…, c9284a1e… | README + index |
| 6 | Smart-account session policy live, 18/18 | 0cab154c… approve; 44395f06…/d94f1131…/2519a3ef… rejected | smart-account-live-evidence.json (+README/index except 44395f06…) |
| 7 | Attestation live + previous-cut CID binding | 58e9a1e3…, 912b2e47…, e2b2e308…, 17a09aa2… | attestation-testnet-evidence.json + manifest |
| 8 | 337 tests breakdown (139+8+11 live-evidence, 12 ZK, 142 Python/7 suites) | — | run_python_tests.py: 142 Python + 36 node frontend; 337 total per README breakdown |
| 9 | Verify + honest scope (testnet, single-party ZK, ephemeral session/demo oracle, previous-cut IPFS, this cut pin pending, no client/marketplace/carrier claim) | CAAIMBF7…, abcca203… | README + index |

No overflow/overlap in any of the 10 frames. Narration matches slide
claims; no invented users/merchants/integrations; x402 = local facilitator,
marketplace/carrier = mock, stated on slide 5 and in narration.

## Stale references for coordinator integration (not edited here —
## parallel lanes were editing these files during this lane)

- `README.md` ~L177: "60-second walkthrough … predates … regeneration
  pending" → 104.8s narrated cut, 337 tests, live smart-account/attestation.
- `README.md` IPFS paragraph: "current demo cut bafkreih7…" → previous
  cut; narrated cut sha/CID above, pin pending.
- `docs/index.html` L239-240 + CID paragraph: same two updates.
- `SUBMISSION-DRAFT.md` ~L154-156, L172: same video updates.
- `docs/stellar-demo-evidence-manifest.json`: still describes previous
  cut correctly as evidence; do not relabel as current without re-pin.

No submission made. Heartbeat lane: stellar-video.
