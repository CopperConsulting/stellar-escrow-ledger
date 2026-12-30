// Recorded proof data, copied verbatim from docs/app/app.js (the Vue-only
// live explorer) so this shell shows the same contracts/transactions.
// Labeled recorded proof in the UI; live reads remain in docs/app/ until
// that surface migrates here. Testnet only.
export const EXPLORER = 'https://stellar.expert/explorer/testnet'

export const CONTRACTS = [
  { id: 'CAAIMBF7JSFEWLYKRAWGWB6ORLNNMD5HHCXZJQEJ2GNNGAAQRXAYJXIB',
    label: 'v2 core escrow — milestone / dispute / claim proof',
    note: 'Earlier deployed contract (not current source). Escrows 0-3 carry the proven lifecycles.' },
  { id: 'CDVFEBTDTWDVMC7YFSLJ2YVCN5XFPY4RLIBILE5EEOQAVXEGZ2SMLY45',
    label: 'v3 escrow — ZK acceptance-code proof',
    note: 'Earlier deployed contract (not current source). ZK release proven on escrow 0.' },
  { id: 'CBUYX3GWZOEY5LL2WXKWBVD6TRHX6K5SKZBKIQ5EF2HJVE6APCOTERUJ',
    label: 'v1 escrow — approve / refund / timelock proof',
    note: 'Earliest deployed contract (not current source).' },
  { id: 'CBOJUYK3TVM2TRALRX6Z32IARENUMWYCLKTXXIGATYRTJF36PL3GFQZ2',
    label: 'Fresh escrow — current source, smart-account live',
    note: 'Deployed 2026-12-29 from current source; escrow id 6 funded with the smart account as client, session approve + scope/exhausted/expired rejections proven live.' },
  { id: 'CCB75GBUWBMR2A374V5BY47QH374CTPAHTXFCLQRTZRY4UMDVIY44HEM',
    label: 'Smart account — session policy (live __check_auth)',
    note: '__check_auth exercised live 2026-12-29. Ephemeral session key, no passkey/wallet. Escrow reads do not apply.' },
]

export const PROVEN_TXS = [
  { label: 'v2 deploy', hash: 'abcca203e485a0cbf927dcc56d079090caf229cc18815e89c669a86b098ac702' },
  { label: 'Milestones funded (0.6 + 0.4 XLM)', hash: '1d6fee913b2338cb6b8d6578ec941215b134ab47b2acbf57b779014d9ca37028' },
  { label: 'Approve milestone 0 (partial release)', hash: '5e9636b552a096299a9390e17dfab8b6cd940a7f805692a695954760b1a099f5' },
  { label: 'Approve milestone 1 (Released)', hash: '74a91042a866149561235994d3960299184635042413eb147d94b7d4497c72b4' },
  { label: 'Dispute locks balance', hash: '558c772ca0461305e207c90baa0a4e24e3a7e560a1bca9700f09b2110cd1ad46' },
  { label: 'Arbitrator rule 70/30 (Settled)', hash: '22105d6651d2550c697e7f49756748acd5847cf3d23d4605909e5544e11c0c40' },
  { label: 'Optimistic claim after window', hash: 'f1c9b93eceb6c43349813c9f72ddba408d994702f7be340072aa763ed4a7e87e' },
  { label: 'USDC milestones funded', hash: '635de0113d871fa7d2fec67453167edc060d4f20448740a47f72a3b8303f9523' },
  { label: 'x402 gate payment', hash: 'c9284a1e511b75275d997368bc77eb0683a73d9c609a559bf6dceb93b3e7fa3f' },
]
