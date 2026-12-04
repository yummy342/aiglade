# Hermes upstream integration

- Source: https://github.com/NousResearch/hermes-agent
- License: MIT (see `agents/hermes/LICENSE`)
- Pinned commit: `0a62610f10cc34d696b2239b2c69fa1ba0f1ca63` (version 0.19.1)
- Checkout: `git submodule update --init agents/hermes`

`freemodel/` is an Aiglade user-plugin overlay, not part of upstream. `aiglade
install` / `aiglade hermes` copies it into
`$HERMES_HOME/plugins/model-providers/freemodel`, which upstream loads after
its bundled providers and lets override them.
