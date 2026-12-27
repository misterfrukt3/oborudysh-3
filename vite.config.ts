import { existsSync } from 'node:fs'
import { resolve } from 'node:path'
import { defineConfig } from 'vite'

const hasDesign = [
  'brand.png',
  'hand-00.webp',
  'ALS-Sector-Preview.woff2',
  'montserrat-latin.woff2',
  'montserrat-cyrillic.woff2',
].every((file) => existsSync(resolve('web/public/art', file)))
const privateDesign = hasDesign && existsSync('web/local-fonts.css') && !process.env.PUBLIC_BUILD

export default defineConfig({
  root: 'web',
  publicDir: 'public',
  define: { __LOCAL_ART__: JSON.stringify(privateDesign) },
  plugins: [
    {
      name: 'optional-local-art',
      transformIndexHtml: {
        order: 'pre',
        handler(html) {
          if (!privateDesign) return html
          return html
            .replace('type="image/svg+xml" href="/art/iris.svg"', 'type="image/png" href="/art/brand.png"')
            .replace(
              '</head>',
              '<link rel="stylesheet" href="/local-fonts.css" />\n<link rel="preload" href="/art/ALS-Sector-Preview.woff2" as="font" type="font/woff2" crossorigin />\n</head>',
            )
        },
      },
    },
  ],
  build: { outDir: '../dist-pilot', emptyOutDir: false, assetsDir: 'assets', sourcemap: false },
})
