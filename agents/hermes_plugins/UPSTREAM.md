# Hermes upstream integration

- Source: https://github.com/NousResearch/hermes-agent
- License: MIT (see `agents/hermes/LICENSE`)
- Pinned commit: `fa60bc5a9064a6af6354f56f0cc3d47763f3e053` (version 0.19.1)
- Checkout: `git submodule update --init agents/hermes`

`freemodel/` is an Aiglade user-plugin overlay, not part of upstream. `aiglade
install` / `aiglade hermes` copies it into
`$HERMES_HOME/plugins/model-providers/freemodel`, which upstream loads after
its bundled providers and lets override them.
