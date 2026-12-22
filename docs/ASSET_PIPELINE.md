# Asset pipeline

How textures, geometry, shaders, fonts and audio get into the running game.
Short version: almost nothing is a file on disk. MindPalace bakes nearly all
of its content in code at runtime. The few disk assets are listed here.

Verified against source on 2026-12-22 (#369). If you change a loader, update
this page in a doc-only commit (AGENTS.md rule 7).

## 1. What ships in the jar

`src/main/resources/` holds exactly one thing: GLSL shaders.

| File pair | Used by |
|---|---|
| `shaders/basic.vert` / `basic.frag` | main scene pass (`render/Renderer.java`) |
| `shaders/hologram.*` | hologram props |
| `shaders/portal.*` | portals |
| `shaders/particle.*` | `render/ParticleBatch.java:29` |

`render/Shader.java` loads a path from the classpath first, which works
inside the jar. If that fails, it falls back to
`src/main/resources/<path>` on disk (`Shader.java:60-72`), so a dev run from
the repo root picks up edited shaders without rebuilding. Some shaders are
inline strings compiled with `new Shader(src, src, true)`:

- the bloom passes (`BloomEffect.java:104-106`)
- the text shader (`FontRenderer.java:154`)

There is no texture, model, font or sound file in the jar.

## 2. What is generated at runtime (no files)

| Asset | Where it comes from |
|---|---|
| Surface textures (walls, floors, books, plaques…) | Solid-colour textures, `new Texture(r, g, b)` (`Renderer.java:104-116`) |
| Gradient and grass textures | `new Texture(top, bottom, h)`; `Texture.grass(size)` |
| Geometry | Built in code from vertex/index arrays (`render/Mesh.java`); the world is composed from primitives such as `Renderer.drawCube` / `drawMesh`. There is no model (OBJ/glTF) loader. |
| Font | Glyph atlas drawn at startup with Java2D (`Monospaced` bold 20) into a `BufferedImage`, then uploaded (`FontRenderer.java:55-70`) |
| Sound and music | Synthesized and streamed through `javax.sound` `SourceDataLine`s (`audio/AudioEngine.java`, `MusicEngine.java`, `StepSequencer.java`) |
| Evolved audio | The genetic audio evolver (`genetics/`) writes each generation as WAV to `~/AIGEN_SYS/mindpalace_memory/evolution/gen-N.wav` and `best.wav` (`GenomeArchive.java:45-51`). That is output (an archive), not an input asset. |
| Ambient effects (fire, fireflies, frost, weather) | `com.mindpalace.blocks` layers composed at the bloom seam; shader/colour parameters only |

## 3. The one runtime image loader: posters

Each room can show a poster image taken from the repo/folder it represents.

1. While a room is being populated, the first file named `.png`, `.jpg`,
   `.jpeg`, `.gif` or `.bmp` becomes the poster
   (`RoomPopulator.java:83-92`, `Room.setPosterImagePath`).
2. When the poster is first seen, `WorldBuilder.getPosterTexture`
   (`WorldBuilder.java:1350-1362`) does three things:
   - It queues `Texture.decode(path, 1024)` on a worker thread.
   - It draws the procedural diagram until the decode is done.
   - It uploads at most one poster per frame.
3. `Texture.decode` (`render/Texture.java:39-70`) uses LWJGL `stb_image`:
   - It forces RGBA and flips vertically through stb's thread-local flag.
   - It downscales anything over 1024 px on its long side, on the worker thread.
4. A failed decode is remembered (`posterLoadFailed`) and the diagram stays.

The selftest covers this path ("12b2. Poster images are decoded off-thread",
`GameEngine.java:5323`).

## 4. Adding a new asset

- **A colour or material:** add a `new Texture(r, g, b)` slot in
  `Renderer.java` next to the existing ones. Prefer this; it fits the perf
  budget (AGENTS.md rule 5).
- **A shader:** drop `name.vert` / `name.frag` into
  `src/main/resources/shaders/` and construct
  `new Shader("shaders/name.vert", "shaders/name.frag")`. Maven packages
  resources automatically; there is no build-time processing step.
- **Geometry:** build a `Mesh(float[] vertices, int[] indices)` in code, or
  compose existing primitives.
- **An image texture from disk:** use `Texture.decode(path, maxDim)` off the
  render thread, then `Texture.upload(pixels)` on it, the same way posters
  do. Never decode a large image on the render thread; a 4000 px poster
  upload stalled a frame.
- **Sound:** synthesize it in `audio/`. There is no sample loader.

Static model or sample loaders don't exist on purpose: target hardware is
HD 510 / 945M-class (AGENTS.md rule 5). Adding one is a design change: file
it, don't slip it in.
