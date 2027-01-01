import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { defineConfig } from 'vite'

const hasDesign = [
  'brand.png',
  'mascot-camera.webp',
  'studio-626.png',
  'studio-628.png',
  'studio-626.glb',
  'studio-628.glb',
  'hand-00.webp',
  'ALS-Sector-Preview.woff2',
  'montserrat-latin.woff2',
  'montserrat-cyrillic.woff2',
].every((file) => existsSync(resolve('web/public/art', file)))
const privateDesign = hasDesign && existsSync('web/local-fonts.css') && !process.env.PUBLIC_BUILD

// Only the workstation with the matching design assets needs the optional
// catalog thumbnails. A public build never reads a private mapping.
const pictures: Record<string, string> = {}
const localCatalog = 'web/catalog-art.local.json'
if (privateDesign && existsSync(localCatalog)) {
  const sources = JSON.parse(readFileSync(localCatalog, 'utf8'))
  for (const [name, file] of Object.entries(sources)) {
    if (
      typeof file === 'string' &&
      /^model-[a-z0-9-]+[.]webp$/.test(file) &&
      existsSync(resolve('web/public/art', file))
    )
      pictures[name] = '/art/' + file
  }
}

export default defineConfig({
  root: 'web',
  publicDir: privateDesign ? 'public' : false,
  define: { __LOCAL_ART__: JSON.stringify(privateDesign), __CATALOG_ART__: JSON.stringify(pictures) },
  plugins: [
    {
      name: 'optional-local-art',
      generateBundle() {
        if (privateDesign) {
          // Keep the poster a small independent file. The remaining frames
          // travel together over the tunnel, only when this pose is visible.
          for (const [clip, last] of Object.entries({
            focus: 18,
            hand: 54,
            down: 16,
            check: 18,
            rest: 15,
          })) {
            const frames = Array.from({ length: last }, (_, i) => {
              const file = clip + '-' + String(i + 1).padStart(2, '0') + '.webp'
              return readFileSync(resolve('web/public/art', file)).toString('base64')
            })
            this.emitFile({
              type: 'asset',
              fileName: 'art/' + clip + '-frames.json',
              source: JSON.stringify(frames),
            })
          }
          this.emitFile({
            type: 'asset',
            fileName: 'art/telegram-headings.css',
            source: readFileSync('web/telegram-headings.css'),
          })
          this.emitFile({
            type: 'asset',
            fileName: 'art/local-fonts.css',
            source: readFileSync('web/local-fonts.css'),
          })
          return
        }
        // Public builds always use the reviewed, original illustrations only.
        for (const name of readdirSync('web/public/art')) {
          if (/^(iris|equipment-[a-z]+)\.svg$/.test(name)) {
            this.emitFile({
              type: 'asset',
              fileName: 'art/' + name,
              source: readFileSync('web/public/art/' + name),
            })
          }
        }
      },
      transformIndexHtml: {
        order: 'post',
        handler(html) {
          if (!privateDesign) return html
          return html
            .replace('type="image/svg+xml" href="/art/iris.svg"', 'type="image/png" href="/art/brand.png"')
            .replace(
              '</head>',
              '<link rel="stylesheet" href="/art/telegram-headings.css" />\n<link rel="stylesheet" href="/art/local-fonts.css" />\n<link rel="preload" href="/art/ALS-Sector-Preview.woff2" as="font" type="font/woff2" crossorigin />\n</head>',
            )
        },
      },
    },
  ],
  build: { outDir: '../dist-pilot', emptyOutDir: true, assetsDir: 'assets', sourcemap: false },
})
