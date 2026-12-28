declare const __CATALOG_ART__: Readonly<Record<string, string>>

// Some isolated browser builds deliberately omit the workstation manifest.
const photos = typeof __CATALOG_ART__ === 'undefined' ? {} : __CATALOG_ART__

/** Only replace a generic category icon. Always preserve a model or unit photo from the server. */
export function modelPhoto(model?: { name: string; photo: string }) {
  if (!model) return '/art/equipment-other.svg'
  if (model.photo?.startsWith('/art/equipment-') && Object.hasOwn(photos, model.name))
    return photos[model.name]
  return model.photo || '/art/equipment-other.svg'
}
