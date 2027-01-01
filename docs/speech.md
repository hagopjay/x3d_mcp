# Make an X3D world talk

`speak_x3d` takes a sentence and writes an X3D head that says it. [Glassvoice](https://github.com/nicholaslocascio/glassvoice) simulates the breath, the vocal folds, the tongue and the lips, so there is no recorded voice and no service to call. The head is an `HAnimHumanoid` whose mouth, tongue and throat move through 24 `HAnimDisplacer` nodes. Clicking it starts one `TimeSensor` that drives the motion and the sound together.

## One-time setup

The tool runs in a local stdio session. It needs Node 20 or later, a Glassvoice checkout and the X3D pack (`glassvoice-x3d.tgz`) unpacked into the checkout's `web` folder. The pack is a separate download, about 25 MB, and is not part of this repository or of Glassvoice.

```bash
git clone --depth 1 https://github.com/nicholaslocascio/glassvoice.git ~/glassvoice
tar xzf glassvoice-x3d.tgz -C ~/glassvoice/web
export GLASSVOICE_DIR=~/glassvoice
uv run x3d-mcp
```

For a desktop client, set `GLASSVOICE_DIR` in the server's environment in the [stdio configuration](../README.md#client-configuration).

`GLASSVOICE_DIR` names code that the server will run, so point it only at a checkout you trust.

## Give a world a voice

```json
{"text": "Welcome. This whole world can talk now.", "world_path": "/path/to/gallery.x3d", "name": "welcome", "position": "0 1.6 0"}
```

This writes three files next to `gallery.x3d` and leaves that file as it is.

| File | What it is |
|---|---|
| `gallery-welcome.x3d` | The world plus one `Transform` holding an `Inline` |
| `welcome.x3d` | The sentence: motion and sound, a few hundred KB |
| `glasshead-guest.x3d` | The head, about 23 MB, shared by every sentence in the folder |

Keep them together. To add a second speaker, call the tool again with `gallery-welcome.x3d` as the world and another `name`.

At scale 1 the head is life size in a world measured in metres. It faces +Z. `position` is a point inside the head: the bust reaches 0.24 m below it and the crown 0.16 m above.

## Without a world

Pass `out_dir` instead of `world_path` and choose a `kind`.

| `kind` | You get |
|---|---|
| `take` | A small file next to a shared `glasshead.x3d`, with camera, lights and background |
| `standalone` | One file with everything inside, about 23 MB |
| `guest` | A small file and `glasshead-guest.x3d`, without camera, lights or background, and a snippet to paste into a world |

`glasshead.x3d` and `standalone` files are X3D 4.1 because they use `EnvironmentLight`. The other files are X3D 4.0.

## Limits

- English, up to 280 characters a call. A short sentence takes roughly 5 to 10 seconds.
- Playback needs HAnim displacers and `IMPORT`/`EXPORT`. X_ITE has both. No other browser has been tried.
- A guest head uses the world's own lights, so a dark world gives a dark head.
- Existing files are kept unless `overwrite` is set. The shared head file is written once and then left alone, so delete it after updating the pack.

## What was checked

The files from a real run pass `validate_x3d` and `validate_semantic` without errors. [`tests/test_speech.py`](../tests/test_speech.py) repeats that check when `GLASSVOICE_DIR` is set, and otherwise uses a stand-in for the voice.
