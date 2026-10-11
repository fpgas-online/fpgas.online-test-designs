# Diagram Views, Family B (State) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Views of the Acorn on a Raspberry Pi 5 in a state: plugs in their sockets, the card in the HAT's slot and screwed to the 2280 standoff, housings on the header. Plus the plugging-in sequence with a before and an after for every change, the result after each group, and the wrong configurations a reader must not make.

**Architecture:** The engine of family A draws one thing. Family B adds *placements*: one thing sitting on another at an attachment item, in a named state. Each placement is a transform into the base thing's frame. A view names its base thing and the state of each placement. The engine draws the base, then each placed thing over it in layer order, with the covered parts of lower layers known to the visibility rules. Plugs and housings are things built from `wiring.toml` (nothing electrical is written twice). Their outlines come from the figures the project lead has ruled on. Every B view is a render-layer line drawing marked unmatched, because no photo of any of these states exists.

**Tech Stack:** Python 3.12 run with `uv run`; Pillow 12.3.0 and fontTools 4.65.0 (the existing pins); pytest; ruff; headless Chrome through `docs/diagrams/chrome.py`. No new dependency.

**Spec:** `docs/superpowers/specs/2026-10-10-diagram-views-design.md` (sections "The model", "A view", "What the engine guarantees", and family B in "View families").

**Built on:** family A as merged: PR #204 (51c9957), PR #296 (3d9b761), and the follow-ups #304 (step pictures, #267) and #305 (pins-only views, muted pins numbered). Read the code, not A's plan, for every interface. Where this plan and the code differ, the code is right and the task says what it adapted.

**Rules from the project lead that bind this family:**
- Issue #267: a view about one part highlights that part at full strength (outline, fill, label). Every other part is only a grey outline and its name. A view about both highlights both; a view about none mutes nothing. This holds across things: in a view about the P1 housing, the P2 housing, the card and the plugs are grey.
- Photo question photo-1, answered "Later": a view with no photo of its state ships as a line drawing, `photo_matched: false`. The plug is drawn from its 1.20 mm pitch. The four photos wanted stay in `photos_wanted`.

## Global Constraints

- Python only through `uv run`; never `python -c`; no file in the system temp directory (use `./tmp-<name>/` in the worktree, never `tmp/`, which has tracked files; remove it after); never redirect stderr to `/dev/null`.
- Every colour is a `palette.py` token; a hex colour in drawing code stops the build.
- A view holds no title and no sentence: a label is at most four words and is the item's name as printed on the part.
- Geometry is in millimetres, and every table has a `source`. A figure nobody has measured is not written, and the code never substitutes a default. Where the project lead has ruled how an unmeasured part is drawn (the plug, from its pitch), the source says so in those words.
- Fail fast and loud: every rule failure raises `DiagramError` naming the view id and the rule. No fallback drawing.
- After every task: `uv run docs/wiring/acorn/gen.py --check` prints `generated/ is up to date`; `uv run docs/diagrams/build.py docs/wiring/acorn --check` prints `views are up to date` (once the task's views are built).
- Lint: `uv run --no-project --with ruff ruff check docs/diagrams docs/wiring/acorn` and `ruff format --check` on the same paths.
- Tests run as CI runs them: `uv run --no-project --python 3.12 --with pytest --with pillow==12.3.0 --with fonttools==4.65.0 pytest docs/diagrams docs/wiring/acorn`. Clear `docs/**/__pycache__` before a run that decides a commit: a file restored within the same second keeps a stale `.pyc`.
- No names of people in any file. Dates day-first or ISO 8601.
- Commits under 400 added lines and 15 files; generated PNGs separately from code; stage and commit in separate commands; never `--no-verify`; each message ends with the session's two attribution lines.
- Nothing is pushed and no pull request is opened by a task; the session lead does that after Task 9.

## Review Focus

1. **A placement whose attachment item is on the other face of its base.** The P1 plug sits on `acorn.p1`, which is on the card's bottom face, and the card is drawn face up in the HAT. Expected: the plug is not drawn in a HAT-top view, and is not counted as visible. A view that highlights it there is refused ("on the face that cannot be seen"). Test in Task 6.
2. **A state that covers the attachment point.** For example, a housing "aligned" so close that it hides the pins it is about to go on. Expected: the build stops naming the view, the moving item and the attachment item. Test in Task 6.
3. **The card's far end against the 2280 standoff.** The card is placed by its M.2 edge in the slot. Its far end must then land on the measured 2280 standoff. If it does not, the slot's or the standoff's geometry is wrong, and the build must say so, not draw a card that floats. The placement declares the check (`lands`, within 1.0 mm, half the M2 screw), so `compose`, `build.py` and `--check` all stop on it, not only a test. Test in Task 4.
4. **A housing turned or shifted in a "wrong" view.** Its marked corner must land on the pin the wrong state puts it on, computed from `wiring.toml`, not drawn by hand. A wrong view must be marked wrong in the manifest so a page cannot show it as the way to do it. Test in Task 7.
5. **A sequence whose earlier step's part disappears.** For example, the P1 housing seated in step 10 is less than a tenth visible in step 12. It can be lost under another filled thing, under the inset, or off the frame's edge. Expected: refused (spec rule) by a sequence-level check the build runs, naming the view, the thing, the step that placed it and the fraction. A part left out of a later step's state is refused by the continuity check. Tests in Tasks 5 and 6.

---

## File Structure

| File | Responsibility |
|---|---|
| `docs/diagrams/place.py` | New. `Placement`, its states and their transforms; `compose(scene, base, states)` gives every drawn item in the base thing's frame with its layer and what covers it |
| `docs/diagrams/model.py` | Items gain an optional `anchor` point; `Scene` takes extra things (the parts built from `wiring.toml`) and the placements |
| `docs/diagrams/views.py` | A view gains `state` and `motion`; a sequence gains its steps' order; validation of both |
| `docs/diagrams/draw.py` | Draws a composed view: placed things over the base by layer, muting across things, the motion arrow, the inset with placed things |
| `docs/diagrams/rules.py` | New. The state rules: one-tenth visibility of earlier steps' parts, the attachment point not covered, a highlighted part on a hidden face |
| `docs/diagrams/build.py` | The manifest gains `state`, `sequence` position and `wrong` |
| `docs/wiring/acorn/parts.py` | New. The plugs and housings as things, from `wiring.toml` and the ruled sizes |
| `docs/wiring/acorn/geometry.toml` | The HAT's four standoffs; `[placements.*]` |
| `docs/wiring/acorn/measure_hat.py` | Prints the standoffs in millimetres (the finding is already in the fit-shoulds commit it carries) |
| `docs/wiring/acorn/views.toml` | The state views, the sequence, the results, the wrong configurations |
| `docs/diagrams/test_*.py`, `docs/wiring/acorn/test_parts.py` | One test file per module above |

---

### Task 1: Carry the three fit-shoulds

The fitting picture of the old generator has three corrections, already written and tested on the local branch `fit-shoulds` (head 1f53bda). They were held for this family. The commits are:

- 6546fae `wiring.toml: where the HAT's 2280 standoff is, measured in its photo`: `measure_hat.py` finds the four M.2 standoffs by their 12, 18 and 20 mm spacing and stores the 2280 one as `card_standoff`.
- 7ccead6 `Fitting, second half: the 2280 standoff boxed, no arrow, the housing labels apart`.
- 1f53bda `generated/: the second fitting halves regenerated and rendered`.

**Files:** as those commits; then whatever main has moved under them.

- [ ] **Step 1:** In the family B worktree (branch from origin/main), `git cherry-pick 6546fae 7ccead6`. Resolve conflicts against main as it now is (PR #304 changed `gen.acorn_photo_down`'s signature and `steps.py` callers; keep both). Do **not** cherry-pick 1f53bda (generated files): regenerate instead.
- [ ] **Step 2:** `uv run --python 3.12 docs/wiring/acorn/gen.py`, then `uv run --python 3.12 docs/wiring/acorn/render.py`. Run the whole test command, `gen.py --check`, `measure_hat.py --check`, ruff. Expected: all pass. The commits' own tests (`test_steps.py`: the labels of each half do not touch, the second half has no arrow, the Pi 5's boxes the standoff) pass.
- [ ] **Step 3:** Look at `acorn-cable-pi5-fit-2.png` and `acorn-cable-blade-fit-2.png`, light and dark: the 2280 standoff is boxed where the photo shows it, there is no arrow under action 4, and the Blade's two housing labels stand apart.
- [ ] **Step 4:** Commit the generated files (at most 15 per commit). Then, and only once the family B pull request has merged, the session lead deletes the local branch `fit-shoulds` (`git branch -D fit-shoulds` and its worktree); not before.

### Task 2: The HAT's standoffs as items

**Files:**
- Modify: `docs/wiring/acorn/measure_hat.py` (`measure_mm` gives the four standoffs in mm), `docs/wiring/acorn/geometry.toml`, `docs/diagrams/match.py` and `test_match.py` (a `standoff` test), `docs/wiring/acorn/test_wiring.py`
- Closes item 4 of issue #302 for the HAT. The card's two plated holes stay on #302: no task here needs them.

**Interfaces:**
- Consumes: `measure_hat.measure()` (it finds the standoffs since Task 1), the edge and centre convention in `measure_hat.py`'s comment (an edge is a pixel boundary; a centre found as a pixel centre is that coordinate + 0.5).
- Produces: items `hat.standoff.2230`, `hat.standoff.2242`, `hat.standoff.2260`, `hat.standoff.2280` (kind `standoff`, face `top`, a box of the measured disc), each with `anchor` at its centre. Task 4 places the card's far end on `hat.standoff.2280`'s anchor.

- [ ] **Step 1: Write the failing tests.** In `test_wiring.py`: the four standoffs in `geometry.toml` equal `measure_hat.measure_mm()`'s, to 0.01 mm. Their centres lie on one line down the board (x within 0.3 mm of each other). Their spacing is 12, 18 and 20 mm within 0.3 mm (the same check `measure_hat.py` makes in pixels, here in millimetres, so a wrong scale fails it). In `test_match.py`: the `standoff` kind's test is the disc differing from its 1 mm ring by at least 12 levels (as the slot's). Mutation: moving `hat.standoff.2280` by 2.0 mm along the board fails it.
- [ ] **Step 2: Run them; see them fail** (no such items).
- [ ] **Step 3:** `measure_mm` gives `standoffs = {"2230": [x0, y0, x1, y1], ...}` in mm, by the same conversion as `m2_slot`. Add `[things.hat.items."standoff.2230"]` and the other three, each with `kind = "standoff"`, `face = "top"`, `box`, `anchor` (the disc's centre) and a `source` naming `measure_hat.py` and the maker's 2230 to 2280 spacing. `model.ITEM_KEYS` gains the optional `anchor` (two numbers, inside the item's own box, else `DiagramError`: test it).
- [ ] **Step 4:** Run; `measure_hat.py --check`; `build.py docs/wiring/acorn` (the whole-HAT views now draw the standoffs; look at `pi5-hat.top` light and dark: four grey or silver discs down the board where the photo has them).
- [ ] **Step 5: Commit** code, then views.

### Task 3: The plugs and housings, built from `wiring.toml`

**Files:**
- Create: `docs/wiring/acorn/parts.py`, `docs/wiring/acorn/test_parts.py`
- Modify: `docs/diagrams/model.py` (`Scene.__init__(things, placements=())` and `Scene.with_things(extra)`), `docs/diagrams/test_model.py`

**Interfaces:**
- Consumes: `wiring.CONNECTORS`, `wiring.CARRIERS["pi5"]`, `steps.housing(c, connector)` (its `first`, `last`, `cavities` and the header's `columns`), the card's measured socket boxes `acorn.p1` and `acorn.p2`.
- Produces: `parts.things(carrier) -> dict[str, model.Thing]` with keys `plug-p1`, `plug-p2`, `housing-p1`, `housing-p2`; `parts.scene(board_dir, carrier) -> model.Scene` (the geometry file's things plus these). Every later task loads scenes through `parts.scene`.

The ruled sizes, each written into the thing's `source` in these words:

- **A plug** (`plug-p1`): the Pico-EZmate plug's outside size is not measured (photos_wanted item 4). The project lead ruled that it is drawn from its 1.20 mm pitch. So: its contacts are six items `plug-p1.contact.1` to `.6` at 1.20 mm pitch in a row; its body is the measured socket box it seats in (`acorn.p1`'s size), with `pin1` at contact 1. Source: "outside size not measured; drawn from the 1.20 mm contact pitch, in the outline of the socket it fills (the project lead's ruling, question photo-1)".
- **A housing** (`housing-p1`): a Dupont housing is 2.54 mm per cavity in each direction. Its size is `columns × 2.54` by `rows × 2.54`, from the housing plan's `first` to `last` on the header's numbering. It has one item per cavity (`housing-p1.cavity.<header pin>`) and the marked corner as its `pin1` at the cavity of `plan.first`. Source: "2.54 mm per cavity, the Dupont housing's pitch; cavities from wiring.toml's housing for P1".
- **No wire** is drawn in family B: wires are family C's. A plug's or housing's cable is not drawn. A test holds that no `wire` item exists in these things.

- [ ] **Step 1: Write the failing tests** (`test_parts.py`):

```python
# SPDX-License-Identifier: Apache-2.0
import pathlib
import sys

import parts
import pytest
import steps
import wiring

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

from diagrams import model

HERE = pathlib.Path(__file__).resolve().parent
PI5 = wiring.CARRIERS["pi5"]
SCENE = parts.scene(HERE, PI5)


@pytest.mark.parametrize("connector", list(wiring.CONNECTORS))
def test_a_housing_has_one_cavity_per_header_pin_it_covers_and_its_marked_corner_on_the_first(connector):
    plan = steps.housing(PI5, connector)
    h = SCENE.things[f"housing-{connector.lower()}"]
    cavities = sorted(int(i.rsplit(".", 1)[1]) for i in h.items if ".cavity." in i)
    assert cavities == list(range(plan.first, plan.last + 1))
    first = h.items[f"housing-{connector.lower()}.cavity.{plan.first}"]
    body = h.items[f"housing-{connector.lower()}"]
    assert first.box.contains(model.Box(*body.pin1, *body.pin1))


@pytest.mark.parametrize("connector", list(wiring.CONNECTORS))
def test_a_housing_is_2_54_mm_a_cavity(connector):
    h = SCENE.things[f"housing-{connector.lower()}"]
    cols = PI5.headers[steps.housing(PI5, connector).header].columns
    rows = len(steps.housing(PI5, connector).cavities) // cols
    assert h.size == pytest.approx((cols * 2.54, rows * 2.54))


@pytest.mark.parametrize("connector", list(wiring.CONNECTORS))
def test_a_plug_is_its_socket_s_size_with_six_contacts_at_1_20_mm(connector):
    plug = SCENE.things[f"plug-{connector.lower()}"]
    socket = SCENE.item(f"acorn.{connector.lower()}").box
    assert plug.size == pytest.approx((socket.x1 - socket.x0, socket.y1 - socket.y0))
    contacts = sorted((i for i in plug.items.values() if i.kind == "contact"), key=lambda i: i.label)
    centres = [((i.box.x0 + i.box.x1) / 2, (i.box.y0 + i.box.y1) / 2) for i in contacts]
    steps_mm = [abs((b[0] - a[0]) + (b[1] - a[1])) for a, b in zip(centres, centres[1:])]
    assert len(contacts) == len(wiring.CONNECTORS[connector]["pins"]) and steps_mm == pytest.approx([1.20] * 5)
    assert "1.20 mm" in plug.source and "photo-1" in plug.source


def test_no_wire_is_drawn_in_family_b():
    assert not [i for t in SCENE.things.values() for i in t.items.values() if i.kind == "wire"]
```

(`Thing` gains `source: str`, from the thing table's own `source`; the loader already requires it. Add the field and a test in `test_model.py` that it is carried.)

- [ ] **Step 2: Run; see them fail** (`no module named parts`).
- [ ] **Step 3: Write `parts.py`** to the description above. `Scene.with_things(extra)` returns a new scene with the extra things. An extra thing whose key is already in the scene raises `DiagramError`. Validation of items runs through `model._item`, so an item outside its thing is refused as in A.
- [ ] **Step 4: Run; ruff; commit** as `diagrams: the plugs and housings as things, from wiring.toml and the ruled sizes`.

### Task 4: Placements and states

**Files:**
- Create: `docs/diagrams/place.py`, `docs/diagrams/test_place.py`
- Modify: `docs/diagrams/model.py` (loads `[placements.*]`), `docs/wiring/acorn/geometry.toml`, `docs/diagrams/frame.py` only if a transform helper belongs there

**Interfaces:**
- Consumes: `model.Scene`, `model.Box`, `parts.scene`.
- Produces:
  - `place.Placement(id, thing, on, face, turn, anchor, states)`, where `states` maps a state name to a `place.State(offset=(dx, dy), turn=0, rows=0)`, with `offset` in the base frame and in millimetres.
  - `place.compose(scene, base, states) -> list[place.Drawn]`. `states` is `{placement id: state name}`; a placement not named is `out` and is not drawn. `place.Drawn` is `(item, box, layer, thing)`, the box in the base thing's frame.
  - `place.covers(drawn, item_id, filled) -> list[Box]`: the outlines of every thing drawn on a higher layer that is not `hidden` and whose key is in `filled`. `filled` holds the things drawn at full strength; the caller knows which those are, because muting is a drawing matter (Task 6).

A placement in `geometry.toml`:

```toml
[placements."card-in-slot"]
thing = "acorn"                 # what is placed
on = "hat.m2-slot"              # the item of the base it attaches to
face = "top"                    # the face of the placed thing that is seen from the base's top
turn = 0                        # quarter turns of the placed thing, before the offset
anchor = "acorn.m2-edge"        # the placed thing's item that meets `on`'s anchor
source = "the M.2 edge in the slot, the card label up as the maker's assembly picture shows (wiring.toml [carriers.pi5.hat] page)"
states.aligned = { offset = [0.0, -12.0] }   # drawn 12 mm short of the slot, with the motion arrow
states.seated = {}
states.screwed = { screw = "hat.standoff.2280" }
# Seated, the card's far end must land on the 2280 standoff: the build stops if it does not (Review Focus 3).
# 1.0 mm is half the M2 screw's 2.0 mm: a far end further off than that would not take the screw.
lands = { item = "acorn.far-end", on = "hat.standoff.2280", within = 1.0 }
```

The states the Acorn on a Pi 5 needs:

| Placement | Base | On | States |
|---|---|---|---|
| `plug-p1-in-p1`, `plug-p2-in-p2` | `acorn` (bottom face) | `acorn.p1`, `acorn.p2` | `out`, `aligned`, `seated` |
| `card-in-slot` | `hat` | `hat.m2-slot` | `out`, `aligned`, `seated`, `screwed` |
| `housing-p1-on-header`, `housing-p2-on-header` | `hat` | `hat.header.pins.<first>-<last>` from the housing plan | `out`, `aligned`, `seated`, and the wrong ones `turned` (half a turn about its centre) and `shifted` (one row down the header, `rows = 1`) |

Two new items the placements attach by, each a thin box across the card at one end, on both faces, with its anchor at its centre:

- `acorn.m2-edge`, at y 80 mm. Source: "the card's 80 mm length (M.2 2280)".
- `acorn.far-end`, at y 0 (the card's frame runs y from the end away from the M.2 edge).

`lands` is a check a placement declares. When the placement is `seated` or `screwed`, `compose` measures the distance from `item`'s anchor (composed) to `on`'s anchor. If it is more than `within` mm, `compose` raises `DiagramError("placement card-in-slot: acorn.far-end lands 2.3 mm from hat.standoff.2280's centre, more than 1.0 mm: the slot's or the standoff's geometry is wrong")`. Every view that draws the card seated therefore stops the build, and so does `build.py --check`. A test cannot pass while the build is wrong.

- [ ] **Step 1: Write the failing tests** (`test_place.py`). Each holds a number worked by hand:
  - A placement with `turn = 90` and an offset puts a placed item's corner at the hand-computed point, on a non-square thing.
  - `face = "bottom"` mirrors x, as `frame.Frame` does.
  - A state names exactly the items it moves: compose with `{"plug-p1-in-p1": "seated"}`, and only `plug-p1.*` items differ from compose with `{}` (spec, Testing: "a state changes exactly the items it names").
  - An unknown state, an unknown placement, or an `on` item not in the base raises `DiagramError` naming it.
  - **Review Focus 3:** with the committed geometry, `compose` of `card-in-slot` seated succeeds, and the test prints the distance found. In a copied geometry (pytest `tmp_path`) with `hat.standoff.2280` moved 2.0 mm along the board, `compose` raises `DiagramError` naming `acorn.far-end`, `hat.standoff.2280` and both distances, and so does `build.build` on that copy. If the committed geometry fails, do not change `within`: fix the geometry (the slot or the standoff, by their measuring scripts), or stop and report.
  - `lands` is refused at load if its `item` is not the placed thing's or its `on` is not the base's; `within` must be a positive number.
  - `housing-p1-on-header` `turned` puts its marked corner (pin1) on header pin `plan.last`. That is the rule `steps.turned()` states, "the cavity of pin n sits on pin first + last - n", taken at n = `plan.first`. `shifted` puts it on `plan.first + columns`, one row on, where `columns` is the header's (`PI5.headers[plan.header].columns`).
- [ ] **Step 2: Run; see them fail.**
- [ ] **Step 3: Write `place.py`** and the loader. A transform is:
  1. turn the placed thing about its anchor;
  2. mirror it if the face seen is not its top;
  3. translate its anchor onto `on`'s anchor;
  4. add the state's offset.

  Placements chain: a plug is placed on `acorn.p1`, and the card is placed on the HAT, so with both placed the plug's transform is the card's composed with its own. `compose` walks the chain from the base.

  Layers: `compose` gives the base's items on layer 0. Each placed thing goes one layer above the thing it is placed on: the card over the HAT, a housing over the HAT, a plug over the card.

  A thing placed on a face of its parent that is not seen from the view (a plug on the card's underside, with the card face up in the HAT) is composed but marked `hidden`. Task 6 draws none of it, and the visibility rules skip it.

  `compose` refuses two placements whose seated boxes overlap on the same layer. Tests: the chained transform, checked by hand for `plug-p1` seated with the card seated; `hidden` set exactly when the parent face is not seen.
- [ ] **Step 4: Run; ruff; commit** as `diagrams: placements and states: one thing on another, as a transform`.

### Task 5: A view in a state, and sequences in order

**Files:** Modify `docs/diagrams/views.py`, `docs/diagrams/test_views.py`.

**Interfaces:**
- Consumes: `place.Placement` (via the scene), `views.View`.
- Produces: `View.state: dict` (placement id to state), `View.motion: tuple` (the moving placement id, or empty), `View.wrong: bool`, and `View.step: int | None` (its position in its sequence, from the order of the views file). `views.load(path, scene)` refuses:
  - a state for a placement the scene does not have;
  - a state name the placement does not have;
  - `motion` naming a placement that is not `aligned` in the view;
  - a `wrong` view whose state uses no wrong state;
  - a sequence whose viewpoint changes a second time. The viewpoint is now `(thing, face, turn)`: the base thing is part of it, because the sequence goes from the card's underside to the HAT from above. A's rule counted `(face, turn)` only; widen it and re-test;
  - **continuity**: a view in a sequence that does not keep every placement an earlier step of the sequence put in place. A placement `seated` (or `screwed`) at step n must be `seated` or `screwed` at every later step, including after the change of viewpoint (the plugs stay seated, though hidden, once the card is in the HAT). A later step may go from `seated` to `screwed`, never back to `aligned` or `out`. The message names the view, the placement and the step that placed it.

- [ ] **Step 1: Write the failing tests**: one per refusal above, each with the message naming the view and the field. Also: two views of one sequence get `step` 1 and 2 in file order, and the manifest (Task 8) uses `step`.
- [ ] **Step 2: Run; see them fail. Step 3: Write. Step 4: Run; ruff; commit** as `diagrams: a view names the state of each placement, and its place in a sequence`.

### Task 6: Drawing a view in a state

**Files:**
- Create: `docs/diagrams/rules.py`, `docs/diagrams/test_rules.py`
- Modify: `docs/diagrams/draw.py`, `docs/diagrams/test_draw.py`, `docs/diagrams/palette.py` (one role for the motion arrow, if no existing role fits; its contrast held by test)

**Interfaces:**
- Consumes: `place.compose`, `place.covers`, the A drawing functions (`_part`, `_label`, `_inset`, `pin1.draw`).
- Produces: `draw.render(scene, view)` handles a view with `state`. The facts gain `"placed": [placement ids drawn]`, `"covered": {item id: fraction visible}` for items of earlier steps, and `"motion": [from, to]` in px.

What is drawn, on top of A's order:

1. The base as in A.
2. Each placed thing in layer order: its board outline as `render-board` with a `render-part-edge` outline, its items as in A. Only the face of it that is seen is drawn: a placed thing's items on its hidden face are not drawn. **Review Focus 1:** a highlighted item on a hidden face raises `DiagramError(f"view {id}: {item} is on the face of {thing} that cannot be seen")`.
3. Muting (#267) across all things: an item is full strength only if it is in the highlight set (or a header's pin under a highlighted header, as in A). Every other item, the placed things' bodies included, is a grey outline with its name. With no highlight, nothing is muted.
4. The motion arrow (`motion`): from the moving thing's anchor, as drawn in the `aligned` state, to the attachment item's anchor; a line with a head; it must not cross a label.
5. Pin 1 of each full-strength connector, now including a housing's marked corner and a plug's contact 1, by A's rules.
6. The inset: the whole base with the placed things on it, in the same state. This task also takes items 1 and 2 of issue #302:
   - When every corner overlaps a highlighted item at all, the frame grows by the inset's size on the side with most room, instead of accepting an overlap under a tenth.
   - The inset is at least 40 px across on its shorter side.

   Test both, and regenerate A's views (their PNGs change; look at them).

Rules (`rules.py`), each raising `DiagramError(f"view {id}: ...")`:
- **One tenth (spec; Review Focus 5):** in a sequence, a thing placed in an earlier step must be at least a tenth visible in every later step from the same viewpoint.
  - "Placed" means its placement first became `seated` there.
  - The thing is measured by its body (the box of its own item, the thing's key), not item by item.
  - Its visible fraction is `frame.visible_fraction(body, frame box, covers)`.
  - The covers are every thing on a higher layer that is drawn filled, whether it belongs to this sequence's earlier steps or not, plus the inset's box (mapped back to millimetres). A muted thing is a grey outline with no fill (#267), so it hides nothing and is not a cover.
  - The frame's edge counts too: a body cut off by the crop is not visible there.
  - A's rule that a highlighted item must be at least half visible now uses the same covers. It took the crop alone before. Test it with the standoff under a filled card (refused) and under a muted card (passes: step 8).
  - The rule does not reach across the sequence's one declared change of viewpoint. From the HAT's top, the plugs on the card's underside cannot be seen at all: they are `hidden`, not covered, and are not measured.
  - The rule needs the whole sequence, so it is `rules.check_sequence(scene, views_of_sequence) -> None`. It renders each step's facts (`draw.render(...)[1]`: the frame in mm, the inset box, the covers) and checks every placed thing at every later step. `build.build` calls it once per sequence, so `build.py` and `--check` both stop on it. The message names the view, the thing, the step that placed it and the fraction found.
- **Attachment (spec; Review Focus 2):** in a view with `motion`, the attachment item's anchor must not be covered by the moving thing.

- [ ] **Step 1: Write the failing tests** (`test_rules.py` and `test_draw.py`):
  - Each rule: a failing fixture built with `dataclasses.replace` on the committed views, and a passing one.
    - Attachment rule: an `aligned` offset so small that the housing covers the header pins it is going on.
    - One-tenth rule, across things: the P2 housing's `aligned` offset changed so that it lies over the seated P1 housing.
    - One-tenth rule, by the inset: a later step whose crop puts the inset over the seated P1 housing.
    - One-tenth rule, by the frame: a later step cropped so the P1 housing is outside it.
    - Each failing fixture goes through `rules.check_sequence` and also through `build.build` on a copied board, which must raise.
  - The plugs are not drawn, and not checked, in the HAT-top views: `facts["placed"]` lists them as hidden.
  - #267 across things: in a view highlighting `housing-p1-on-header`, every group of the P2 housing, the card and the HAT's parts holds no colour token but `render-muted` and no filled shape (the A2 test's parser, over every muted item).
  - A state changes exactly the items it names, now in the drawing: the item ids drawn for `{"card-in-slot": "seated"}` minus those for `{}` are the card's visible-face items.
  - Light and dark differ only in colour (A's test, over the new views).
- [ ] **Step 2: Run; see them fail.**
- [ ] **Step 3: Write.**
- [ ] **Step 4: Run; then look.** Render every new view light and dark (Task 7 declares them; for this task use a scratch views file under `./tmp-draw/`). For each, check:
  - every placed part sits where its attachment is;
  - an aligned part is offset along its arrow;
  - the highlighted part is the one obvious thing;
  - nothing but the highlight is coloured (#267);
  - the inset shows the same state.

  Remove `./tmp-draw/`.
- [ ] **Step 5: Ruff, `gen.py --check`, commit** as `diagrams: a view drawn in a state: placed things, muting across them, the motion arrow, the state rules`.

### Task 7: The views of the plugging-in sequence, the results, the wrong configurations

**Files:** Modify `docs/wiring/acorn/views.toml`; create `docs/wiring/acorn/test_state_views.py`.

The sequence follows the fitting actions of `steps.fit_actions(c)` for the Pi 5 (actions 3 to 5; 1, 2 and 6 have no geometry). One viewpoint change, declared: from the card's underside (actions 3) to the HAT from above (4 and 5).

| Id | Sequence step | State | Highlight | Motion |
|---|---|---|---|---|
| `acorn-pi5.fit.p1-out` | 1 | none | `acorn.p1` | |
| `acorn-pi5.fit.p1-aligned` | 2 | `plug-p1-in-p1 = aligned` | `plug-p1` | `plug-p1-in-p1` |
| `acorn-pi5.fit.p1-seated` | 3 | `seated` | `plug-p1` | |
| `acorn-pi5.fit.p2-aligned` | 4 | P1 seated, `plug-p2-in-p2 = aligned` | `plug-p2` | `plug-p2-in-p2` |
| `acorn-pi5.fit.p2-seated` | 5 | both seated | `plug-p2` | |
| `acorn-pi5.fit.card-aligned` | 6 (the HAT from above) | `card-in-slot = aligned` | `acorn` | `card-in-slot` |
| `acorn-pi5.fit.card-seated` | 7 | `seated` | `acorn` | |
| `acorn-pi5.fit.card-screwed` | 8 | `screwed` | `hat.standoff.2280` | |
| `acorn-pi5.fit.housing-p1-aligned` | 9 | card screwed, housing P1 aligned | `housing-p1` | `housing-p1-on-header` |
| `acorn-pi5.fit.housing-p1-seated` | 10 | seated | `housing-p1` | |
| `acorn-pi5.fit.housing-p2-aligned` | 11 | P1 seated, P2 aligned | `housing-p2` | `housing-p2-on-header` |
| `acorn-pi5.fit.housing-p2-seated` | 12 | both seated | `housing-p2` | |
| `acorn-pi5.result.plugs` | result | both plugs seated, the card's underside | none | |
| `acorn-pi5.result.fitted` | result | card screwed, both housings seated, the HAT from above | none | |
| `acorn-pi5.wrong.housing-p1-turned` | wrong | P1 housing `turned` | `housing-p1` | |
| `acorn-pi5.wrong.housing-p1-shifted` | wrong | P1 housing `shifted` | `housing-p1` | |

The State column lists what each step changes. By continuity (Task 5), each view's `state` also holds every placement an earlier step put in place:

- steps 4 to 5 keep the P1 plug `seated`;
- steps 6 to 12 keep both plugs `seated` (hidden under the card from the HAT's top);
- steps 9 to 12 keep the card `screwed`;
- steps 11 and 12 keep the P1 housing `seated`.

Write each view's `state` in full; the continuity check refuses a view that leaves one out.

Step 8 highlights the standoff under the card. Under #267 the card is muted there, a grey outline with no fill, so it hides nothing, and the standoff counts as visible (see "covers" in Task 6).

Before and after for every change: each `aligned` is the before and the next `seated` (or `screwed`) the after.

**Not in this family: "TX and RX swapped".** The spec lists it among B's wrong configurations. It is a wiring fault: two wires in each other's cavities. Its view needs the cavities' wires, which are family C's items, so it moves to C's plan. Say so in the pull request.

- [ ] **Step 1: Write the failing tests** (`test_state_views.py`):
  - Every id above exists, in the sequence `acorn-pi5.fit` in this order (steps 1 to 12).
  - The sequence changes viewpoint exactly once, between steps 5 and 6.
  - Every `aligned` view is followed by a `seated` or `screwed` view of the same placement.
  - The two wrong views have `wrong = true`.
  - **Review Focus 4:** in `acorn-pi5.wrong.housing-p1-turned`, the housing's marked corner is drawn over header pin `plan.last` (read back from the drawing's groups); in `-shifted`, over pin `plan.first + columns`. Both are derived from `steps.housing(PI5, "P1")` and the header's `columns`, not written.
- [ ] **Step 2: Run; see them fail. Step 3: Add the views. Step 4: Run; `build.py docs/wiring/acorn`; look at every new PNG light and dark** against the old `acorn-cable-pi5-fit-1.png` and `-fit-2.png` (the same actions, hand-drawn). The plug goes in with contact 1 at the socket's pin 1 end. The card goes in label up, its far end on the 2280 standoff. Each housing's marked corner is on the pin its fitting action names.
- [ ] **Step 5: Commit** `views.toml` and the test, then the PNGs (at most 15 files each).

### Task 8: The manifest for states

**Files:** Modify `docs/diagrams/build.py`, `docs/diagrams/test_build.py`, `docs/wiring/acorn/README.md` (the Views section: states, sequences, wrong views).

**Interfaces:** each `views.json` entry gains `"state"` (the view's placement states, sorted), `"step"` (its position in its sequence, or `null`), and `"wrong"` (bool). `photo_matched` stays `false` for every view: no photo of any state exists. The four `photos_wanted` stay.

- [ ] **Step 1: Write the failing tests**: each new field equals its source in `views.View` (A2's pattern: checked against the loaded views, not only the committed file). A view marked `wrong` is listed with `wrong: true`. No view has `photo_matched: true`.
- [ ] **Step 2: Run; see them fail. Step 3: Write; regenerate. Step 4: `build.py --check`; commit.**

### Task 9: Whole-family verification

- [ ] **Step 1:** From the worktree root, run and read all of the output: ruff check and format --check; the whole test command; `gen.py --check`; `build.py docs/wiring/acorn --check`; `measure_hat.py --check`; `measure_card.py --check`; `git status --short`. Expected: no finding; every test passes; both up to date; both measure checks pass; a clean tree.
- [ ] **Step 2:** Open every PNG in `generated/views/`, light and dark, and confirm Task 6 Step 4's list and Task 7 Step 4's on the committed files.
- [ ] **Step 3:** Report to the session lead:
  - the views drawn, by id;
  - the test count;
  - anything the plan said that turned out different;
  - every figure the views draw that is not measured (the plug's outside size; anything found while building).

---

## What family B does not do

| Not here | Where |
|---|---|
| Wires, cavities' wires, the build view, assembly steps per wire, verification probe points, "TX and RX swapped" | Family C |
| The as-laid view, the finished cable in place, the three-layer and variants figures, `figures.toml` | Family D |
| The photo layer (`layer = "photo"`) | When a photo of a state exists (photos_wanted item 2: an Acorn in its HAT with cables fitted). Until then every view is render-layer and unmatched |
| The card's two plated holes; the sockets' contacts drawn on the card; pin-range orientation; the pin-range views' height; where the fitting views go on the docs page | Issue #302, items 4 (the card's part), 5, 7, 3 and 6 |
| The Compute Blade | Family E |
| Placing the views on pages | The docs lane |

## Measurements nobody has

None blocks family B; each is drawn by a ruling or is not drawn.

| Figure | How B draws it | Wanted for |
|---|---|---|
| The Pico-EZmate plug's outside size | the socket's outline it fills, contacts at 1.20 mm (ruled) | the plug to scale out of its socket |
| The height of the card above the HAT, of the plug below the card | not drawn: every B view is from above or below | a side view, if a page ever needs one |
| A photo of any of these states | none: line drawings, unmatched | the photo layer |
