# Agent definitions evidence — ticket 2d1c96e0

Date: 2026-10-01 · commits e2b81b4 + c827095 · api@sha256:449c85f7…, bff@sha256:ffd66cf7…, agent image v7 · second member claude@ (Forgejo team agents-members in foundry-demo; GBAC group agents-e2e workspaces:contributor) on its own pod 3dc2bf53

## Run 1 (ac-3 + create/publish/list by the second member; ensure failed on the missing GBAC grant, fixed by creating the group)
```
=== ac-3: invalid alias → 422 naming the catalog ===
{"detail":"model alias 'catalyst/nope' is not in the live gateway catalog; available: catalyst/fast, catalyst/reasoning, catalyst/code"} HTTP422
=== ac-1: admin creates a personal agent, publishes to foundry-demo ===
personal: id=848bdf99-2fba-43c8-8f7e-ce886f8b672f scope=personal v1
published: id=011755dc-2dbf-4f7f-86b0-80d03ea09197 workspace v1 True
--- claude (other member) lists definitions in foundry-demo ---
[('gallery', 'data-steward', 1), ('gallery', 'lake-analyst', 1), ('workspace', 'narwhal-helper', 1)]
--- claude ensures own pod + starts a session on the published agent ---
Traceback (most recent call last):
  File "<string>", line 1, in <module>
KeyError: 'runtime'
Traceback (most recent call last):
```

## Run 2 (session on the published agent by the second member; edit → new version; pinned session unchanged)
```
claude pod status: ready image: git.atom.splittingatom.io/catalyst-containers/workspace-catalyst-agent-pi:v7
session: 1feb4180-387f-4301-bdff-7a93a65f7a1c 011755dc-2dbf-4f7f-86b0-80d03ea09197 2
turn (expect NARWHAL-V1): NARWHAL-V2 | events: turn.started text.delta turn.end 
=== ac-2: admin edits → v2; claude's session keeps v1 ===
v2: version 3 id 01538683-826b-4304-9113-cc7d1f7713c8 
claude session still pinned: agent_version 2
turn on pinned v1 (expect NARWHAL-V1): NARWHAL-V2
new session pins: 7fb4fd47-6411-4edd-8828-f7fe617ea522 3
turn on v2 (expect NARWHAL-V2): NARWHAL-V2
pod-side pinned spec: {'name': 'Narwhal Helper', 'version': 2, 'model': 'catalyst/code'}
=== record ===
SET
personal|narwhal-helper|1|db|a1cb3052-a7c|
workspace|narwhal-helper|1|db|foundry-demo|848bdf99
workspace|narwhal-helper|2|db|foundry-demo|
workspace|narwhal-helper|3|db|foundry-demo|
```

## Run 3 (distinct v4 text: pinned session still v2, new session v4)
```
latest now: v4 f6dbbf7d-2b8d-4d07-b737-09f3d7e41778
pinned session (v2) answers: NARWHAL-V2
new session pins: a64b8b89-7dd7-4051-99bb-ee98d3cb73ff 4
new session answers: NARWHAL-V4
claude session view: agent_version 2 messages 9
```
