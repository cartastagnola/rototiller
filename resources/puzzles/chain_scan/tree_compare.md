# Tree system against the current one

Heights 0 to 9,579,574: 172,444,345 spends, 1,236 layer trees.

## 1. Layer trees against layered puzzle fingerprints

- trees whose labels in pre-order are not what the current walk gives: 0 (0 spends)
- layered puzzle fingerprints: 1,236; with more than one tree (what the flat list hides): 0 (0 spends)
- trees of 2+ layers: 1,078; branching (a layer with 2+ child layers): 563 trees, 4,374,586 spends of 22,172,252
- child layers of a known layer that are not at its `inner_arg` (data beside the inner puzzle, or a missing `inner_arg`): 166
  - 132 trees: `action` argument 1 (inner_arg: None)
  - 26 trees: `nft_ownership_layer` argument 3 (inner_arg: 4)
  - 2 trees: `eml_transfer_program_covenant_adapter` argument 1 (inner_arg: None)
  - 2 trees: `covenant_layer` argument 2 (inner_arg: 3)
  - 2 trees: `p2_parent_v2` argument 1 (inner_arg: None)
  - 1 trees: `exigent_metadata_layer` argument 3 (inner_arg: 5)
  - 1 trees: `forge_multi_reserve_finalizer` argument 4 (inner_arg: None)
- against `db/DBiller_puzzles.db` on the same heights: 172,467,115 spends there, 172,444,345 here; 1,186 of 1,236 fingerprints have the same count
  - current 140,844, trees 0: `cat_v2 | puzzle | ?6a686612`
  - current 0, trees 140,484: `cat_v2 | puzzle`
  - current 96,773, trees 0: `cat_v2`
  - current 0, trees 74,869: `cat_v2 | (q . conditions)`
  - current 0, trees 21,559: `cat_v2 | identity`
  - current 139,699,960, trees 139,681,966: `p2_delegated_puzzle_or_hidden_puzzle`
  - current 0, trees 2,218: `singleton_top_layer_v1_1 | nft_state_layer | nft_ownership_layer | nft_ownership_transfer_program_one_way_claim_with_royalties | (q . conditions)`
  - current 2,218, trees 0: `singleton_top_layer_v1_1 | nft_state_layer | nft_ownership_layer | nft_ownership_transfer_program_one_way_claim_with_royalties`
  - current 1,545, trees 0: `cat`
  - current 0, trees 1,544: `cat | (q . conditions)`
  - current 7,401,365, trees 7,400,225: `cat_v2 | p2_delegated_puzzle_or_hidden_puzzle`
  - current 4,146,751, trees 4,146,042: `p2_singleton_or_delayed_puzhash`
  (the current DB still has the fingerprints from before the not-curried inner puzzle change, until `refingerprint` and a rescan)

## 2. Layered puzzles one or two edits from a known one

With an unknown mod curried twice collapsed into one node (`+?mod`, as `+` for a known puzzle): 1,236 trees become 540.

Trees with an unknown layer (2+ layers): 133 (749,060 spends); 121 of them (747,980 spends) are 1 or 2 edits from a tree whose layers are all known and share a layer with it (1 edit: 107).

| spends | edits | unknown tree | nearest known | its label |
|---:|---:|---|---|---|
| 315,288 | 1 | `singleton_top_layer_v1_1(2=?94bb8d5d)` | `singleton_top_layer_v1_1(2=router)` | router (contract) |
| 114,631 | 1 | `cat_v2(3=?9a6c5ff6)` | `cat_v2(3=p2_delegated_puzzle_or_hidden_puzzle)` | CAT standard transaction |
| 81,141 | 1 | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=?9a6c5ff6)))` | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=p2_delegated_puzzle_or_hidden_puzzle)))` | NFT_V1 |
| 52,792 | 1 | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=+?0964de17)))` | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=p2_delegated_puzzle_or_hidden_puzzle)))` | NFT_V1 |
| 30,336 | 1 | `cat(3=?9a6c5ff6)` | `cat(3=p2_delegated_puzzle_or_hidden_puzzle)` | CAT (key) |
| 26,173 | 1 | `cat_v2(3=+?87a17c3e)` | `cat_v2(3=p2_delegated_puzzle_or_hidden_puzzle)` | CAT standard transaction |
| 26,173 | 2 | `singleton_top_layer_v1_1(2=+?06e3f924(1=+?745f24f6))` | `singleton_top_layer_v1_1(2=did_innerpuz(1=p2_delegated_puzzle_or_hidden_puzzle))` | DID (key) |
| 24,761 | 1 | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=+?ad877ec0)))` | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=p2_delegated_puzzle_or_hidden_puzzle)))` | NFT_V1 |
| 13,928 | 1 | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=+?9fd85613)))` | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=p2_delegated_puzzle_or_hidden_puzzle)))` | NFT_V1 |
| 12,599 | 1 | `singleton_top_layer_v1_1(2=+?9ef9374a)` | `singleton_top_layer_v1_1(2=router)` | router (contract) |
| 11,201 | 1 | `singleton_top_layer_v1_1(2=+?2576e15e)` | `singleton_top_layer_v1_1(2=router)` | router (contract) |
| 9,163 | 1 | `cat_v2(3=+?f992d595)` | `cat_v2(3=p2_delegated_puzzle_or_hidden_puzzle)` | CAT standard transaction |
| 6,326 | 1 | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=index_wrapper(2=+?87a17c3e))))` | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=index_wrapper(2=p2_delegated_by_singleton))))` | NFT (singleton) |
| 6,297 | 1 | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=+?1d48de8f)))` | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=p2_delegated_puzzle_or_hidden_puzzle)))` | NFT_V1 |
| 4,431 | 2 | `singleton_top_layer_v1_1(2=+?06e3f924(1=+?c5d05613))` | `singleton_top_layer_v1_1(2=did_innerpuz(1=p2_delegated_puzzle_or_hidden_puzzle))` | DID (key) |
| 2,369 | 1 | `cat_v2(3=+?a3c21438)` | `cat_v2(3=p2_delegated_puzzle_or_hidden_puzzle)` | CAT standard transaction |
| 2,072 | 1 | `cat_v2(3=+?11b78a8a)` | `cat_v2(3=p2_delegated_puzzle_or_hidden_puzzle)` | CAT standard transaction |
| 1,596 | 1 | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=+?6b41e2f6)))` | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=p2_delegated_puzzle_or_hidden_puzzle)))` | NFT_V1 |
| 1,116 | 1 | `cat_v2(3=+?be055d94)` | `cat_v2(3=p2_delegated_puzzle_or_hidden_puzzle)` | CAT standard transaction |
| 1,002 | 1 | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=+?715e760e)))` | `singleton_top_layer_v1_1(2=nft_state_layer(4=nft_ownership_layer(3=nft_ownership_transfer_program_one_way_claim_with_royalties, 4=p2_delegated_puzzle_or_hidden_puzzle)))` | NFT_V1 |
| 563 | 1 | `singleton_top_layer_v1_1(2=+?679d2a21)` | `singleton_top_layer_v1_1(2=router)` | router (contract) |
| 543 | 1 | `singleton_top_layer_v1_1(2=+?b4023b35)` | `singleton_top_layer_v1_1(2=router)` | router (contract) |
| 522 | 2 | `singleton_top_layer_v1_1(2=+?06e3f924(1=+?aedd3124))` | `singleton_top_layer_v1_1(2=did_innerpuz(1=p2_delegated_puzzle_or_hidden_puzzle))` | DID (key) |
| 443 | 1 | `cat_v2(3=+?c9d2983e)` | `cat_v2(3=p2_delegated_puzzle_or_hidden_puzzle)` | CAT standard transaction |
| 391 | 1 | `singleton_top_layer_v1_1(2=+?6bf61e08)` | `singleton_top_layer_v1_1(2=router)` | router (contract) |

## 3. Puzzle mods: shared code

Index: 519 catalog puzzles with code, 394 unknown mods met by the scan; subtrees of 12+ nodes, each weighted by how few mods have it.

- check on the catalog's own versions (75 puzzles named `_CHANGED_FOUND_ON_`): the best match is another version of the same puzzle for 52 (the same file name, also in another project: 64); median share of the code found in the best match: 80% (exact subtrees: 52, 80%)
- unknown mods by the share of their code found in a catalog puzzle (shapes): 90%+: 18, 60-90%: 12, 30-60%: 33, under 30%: 331
- with exact subtrees the best match is 60%+ for 30, with shapes for 30

| spends | unknown mod | best matches by shape: share of the mod found in it (jaccard) | best exact |
|---:|---|---|---|
| 405,978 | `?9a6c5ff6` | cni-settlement_payments 100% (5%) | cni-settlement_payments 100% (5%) |
| 315,292 | `?94bb8d5d` | _puzzles-member_puzzles-bls_member 100% (55%), er_puzzles-bls_with_taproot_member 100% (15%) | _puzzles-member_puzzles-bls_member 100% (55%) |
| 260,293 | `?58006121` | slot_machine-singleton-slot 72% (31%) | slot_machine-singleton-slot 72% (31%) |
| 120,381 | `?f992d595` | zzles-passkey_member_puzzle_assert 7% (0%), zles-member_puzzles-passkey_member 7% (0%) | zzles-passkey_member_puzzle_assert 7% (0%) |
| 59,245 | `?a68bf288` | cni-singleton_top_layer 5% (0%), hine_rue-singleton-state_scheduler 5% (2%) | cni-singleton_top_layer 5% (0%) |
| 52,792 | `?0964de17` | opulis_puzzles-mint_offer_delegate 13% (4%), olslot_puzzles-mint_offer_delegate 13% (4%) | opulis_puzzles-mint_offer_delegate 13% (4%) |
| 40,123 | `?63e7d759` | warp-wrapped_assets-cat_burner 1% (0%), cni-dao_puzzles-dao_treasury 1% (0%) | warp-wrapped_assets-cat_burner 1% (0%) |
| 32,500 | `?87a17c3e` | ingleton-p2_delegated_by_singleton 95% (60%), cni-vc_puzzles-revocation_layer 2% (0%) | ingleton-p2_delegated_by_singleton 95% (60%) |
| 31,126 | `?06e3f924` | slot_machine-singleton-action 71% (14%), zles-standard_vc_revocation_puzzle 4% (1%) | slot_machine-singleton-action 71% (14%) |
| 26,173 | `?745f24f6` | achine-singleton-reserve_finalizer 15% (5%), rd_distributor-withdraw_incentives 3% (1%) | achine-singleton-reserve_finalizer 15% (5%) |
| 24,761 | `?ad877ec0` | opulis_puzzles-mint_offer_delegate 56% (4%), olslot_puzzles-mint_offer_delegate 56% (4%) | opulis_puzzles-mint_offer_delegate 56% (4%) |
| 21,282 | `?00d20b97` | uit-circuit_puzzles-atom_announcer 100% (4%), ner_v1_CHANGED_FOUND_ON_26_07_27_3 8% (0%) | uit-circuit_puzzles-atom_announcer 100% (4%) |
| 13,928 | `?9fd85613` | opulis_puzzles-mint_offer_delegate 13% (4%), olslot_puzzles-mint_offer_delegate 13% (4%) | opulis_puzzles-mint_offer_delegate 13% (4%) |
| 12,599 | `?9ef9374a` | es-programs-backup_oracle_mutation 1% (0%) | es-programs-backup_oracle_mutation 1% (0%) |
| 11,341 | `?481089e1` | ingleton-p2_delegated_by_singleton 5% (3%), tion_puzzles-enforce_dpuz_wrappers 2% (1%) | ingleton-p2_delegated_by_singleton 5% (3%) |
| 11,201 | `?2576e15e` | - | - |
| 9,645 | `?2322aad5` | _delegated_puzzle_or_hidden_puzzle 82% (16%), cni-p2_1_of_n 6% (1%) | _delegated_puzzle_or_hidden_puzzle 82% (16%) |
| 7,906 | `?7f50639a` | -games-spacepoker-clsp-onchain-end 3% (0%) | -games-spacepoker-clsp-onchain-end 3% (0%) |
| 7,452 | `?f38ae27c` | - | - |
| 6,297 | `?1d48de8f` | opulis_puzzles-mint_offer_delegate 13% (4%), olslot_puzzles-mint_offer_delegate 13% (4%) | opulis_puzzles-mint_offer_delegate 13% (4%) |
| 5,573 | `?a3c21438` | cni-vc_puzzles-revocation_layer 11% (2%), ken_tail_CHANGED_FOUND_ON_26_07_02 8% (1%) | cni-vc_puzzles-revocation_layer 11% (2%) |
| 5,438 | `?990fc5fa` | - | - |
| 4,431 | `?c5d05613` | slot_machine-singleton-finalizer 28% (8%), ot_machine_rue-singleton-finalizer 18% (7%) | slot_machine-singleton-finalizer 28% (8%) |
| 3,472 | `?18e8d787` | n_identity_prepare_announcement_v1 9% (2%), cni-singleton_top_layer_v1_1 7% (1%) | n_identity_prepare_announcement_v1 9% (2%) |
| 3,024 | `?899a1fd1` | cni-singleton_top_layer 3% (0%), hine_rue-singleton-state_scheduler 3% (2%) | cni-singleton_top_layer 3% (0%) |
| 3,021 | `?fa97608e` | - | - |
| 2,566 | `?be055d94` | -architecture_puzzles-restrictions 23% (3%), -actions-xchandles-initiate_update 23% (1%) | -architecture_puzzles-restrictions 23% (3%) |
| 2,072 | `?11b78a8a` | rd_distributor-withdraw_incentives 3% (2%), on_inner_CHANGED_FOUND_ON_26_04_10 2% (0%) | rd_distributor-withdraw_incentives 3% (2%) |
| 1,731 | `?d5132bfd` | - | - |
| 1,596 | `?6b41e2f6` | opulis_puzzles-mint_offer_delegate 13% (4%), olslot_puzzles-mint_offer_delegate 13% (4%) | opulis_puzzles-mint_offer_delegate 13% (4%) |
