# ampio-mqtt project instructions

## Markdown

- Do not hand-manage line breaks in `.md` files. Prettier owns the wrapping:
  `.prettierrc` sets `proseWrap: always` (80 columns), and tables and code
  blocks stay as long as they need to be. Run
  `git ls-files '*.md' | xargs npx prettier@3.6.2 --write` after edits, or let
  the pre-commit hook do it. The tracked set is the subject, so scratch files
  you keep in the clone are left alone. CI rejects unwrapped prose.
- Write documentation prose in Simplified Technical English: short sentences (25
  words maximum), no semicolons, the modals can/will/must only, conditions
  before commands, one word per concept.
- Reader-facing docs never reference GitHub issues. State each caveat in place.
  `docs/untapped-surfaces.md` is the one page that links to the tracker, and
  every entry there must read alone.

## Checks

- `uv run pytest -q`, `uv run ruff check src tests tools`,
  `uv run ruff format --check src tests tools`,
  `uv run mypy src/ampio_mqtt tools`, and `uv run pyright` must pass before a
  commit. CI runs all five. `uvx pre-commit install` wires the ruff, prettier
  and secret-scan hooks locally.

## Evidence for issues and pull requests

The bug form and the pull request template ask for this evidence.
`gh issue create --body` and `gh pr create --body` do not load them. If you use
one of these commands, put the same evidence in the body.

- Every bug report gives the library version, the Ampio Designer version and the
  account type (administrator or standard). If you know the M-SERV version, give
  it too. The browser tab shows the Designer version. If you cannot open
  Designer, write `unknown`.
- If the library refuses a reply, give the `Refused an Ampio reply on` log line.
  That line is enough for an issue.
- A change to the parser or to `classify()` needs one real row from each reply
  that the change depends on. It also needs a test that fails without the
  change. Name the M-SERV version and the Designer version that the row comes
  from.
- If a row does not come from a real M-SERV, say that it is synthetic. The test
  helper `details()` fills each missing column with a default, so its output
  does not prove the shape of a real row.
- Keep each column and each JSON type in a row. `null`, an empty string and a
  missing column are three different facts.
- Never post a whole reply. Replies hold device names, room names and the street
  address. Replace the account name with `<user>` and each name with `x`.
