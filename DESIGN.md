---
name: Bonsai website
colors:
  sky-top: "#5aa7ec"
  sky-low: "#cbe7fb"
  ink: "#0d2817"
  moss: "#8fdc78"
  moss-deep: "#3f8a3a"
  red: "#ec5a45"
  plate: "#18201b"
  light: "#f0f6ea"
  soft: "#bccbbd"
typography:
  headings: Archivo 850, tight tracking
  body: Archivo 400, 18px
  depth-and-steps: Jersey 10
block: 48px, 32px on small screens
---

# Bonsai website: dig down

The page is one side-on slice of a Minecraft world. Sky is at the top, bedrock at the bottom, and reading is digging.
This describes `site/`. The desktop app has its own look in `bonsai/gui/theme.py`.

- **Ground:** `ground.js` draws every block on one canvas from original 16-pixel tiles in the style of the game. Never copy textures out of Minecraft. Keep the block size a multiple of 16px so the pixels stay even. Order is grass, dirt, stone, deepslate, bedrock; the layers follow the page's height.
- **Caves:** all text below the surface sits in a cave. Add `data-cave="1"` to an element and the ground opens around it. The number is the padding in blocks. Never put text on bare rock.
- **Green acts, red removes:** green is for downloading, and red only for land that would be deleted and the button that deletes it.
- **Edges are square** and buttons have a lit top and a dark foot, like a block. No rounded corners, glass or glows apart from torches.
- **Jersey 10** is only for the depth gauge and step numbers.
- **Screenshots** are close-ups of one part of the app at double resolution, never the whole window.
- **Where pictures come from:** every image in `site/img` was made by Bonsai from test worlds with made-up names. None are AI generated.
- **Motion:** the falling chunks in `world.js` are the one big moment. Reduced motion jumps straight to the result. Without WebGL 2 the button still works, swapping two still pictures. Raise the `?v=` numbers in `index.html` when a script or the stylesheet changes.
- **3D code** must use plain vertex attributes. Direct3D on Windows rejected a version built on `gl_VertexID` and texture lookups.
