# Settings evidence — ticket cd20ee52

Date: 2026-10-01 · commit 08fe510 · api@sha256:16f17148…, bff@sha256:43b61212…, agent image v8 · member claude@ on pod 3dc2bf53 (ns catalyst-ws-a54d7c34ea)

```
=== reset levels ===
=== ac-1: effective with provenance (all fields) ===
   default_agent_id = None <- platform
   default_model = catalyst/code <- platform
   approval_mode = ask-on-write <- platform
   enabled_skills = [] <- platform
   enabled_connections = [] <- platform
   ui_prefs = {} <- platform
  precedence: ['user_workspace', 'user_global', 'workspace', 'platform']
=== ac-3: workspace admin default < user-workspace > user-global ===
admin sets workspace default: workspace catalyst/reasoning 
  effective: {'default_model': ('catalyst/reasoning', 'workspace'), 'approval_mode': ('ask-all', 'workspace')}
claude (member, not admin) tries workspace default: HTTP 403
claude user-global: user_global 
  effective: {'default_model': ('catalyst/code', 'user_global'), 'approval_mode': ('ask-all', 'workspace')}
claude user-workspace: user_workspace 
  effective: {'default_model': ('catalyst/fast', 'user_workspace'), 'approval_mode': ('ask-all', 'workspace')}
invalid alias: {"detail":"model alias 'catalyst/nope' is not in the live gateway catalog; available: catalyst/fast, catalyst/reasoning, catalyst/code"}
=== ac-2: change default model mid-conversation → next turn, no pod restart ===
unpinned session 5562a6fd-0a9d-442d-b7af-7569b71399ad
turn1: one | runtime.waking turn.started text.delta turn.end 
pod: ws-a54d7c34ea-5455fd894f-szh6p (started 2026-10-01T04:09:48Z)
pod-side model after turn1: catalyst/code | process live
set user-workspace default_model=catalyst/fast: HTTP 200
turn2: two
pod-side model after turn2: catalyst/fast | process live
same pod, no restart: ws-a54d7c34ea-5455fd894f-szh6p == ws-a54d7c34ea-5455fd894f-szh6p restarts=0
adapter log: 
gateway usage by alias (last 2 model events): "alias": "catalyst/fast" "alias": "catalyst/code" 
```
