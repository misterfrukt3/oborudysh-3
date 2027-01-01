// Keep in sync with app.help_content.allowed_url. Never turn arbitrary answer text into markup.
const host = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,58}[a-z0-9])$/i
const privateSuffix = /\.(?:arpa|example|home|internal|invalid|lan|local|localhost|localdomain|test)$/i

export function helpUrl(value: string) {
  if (
    !/^https:\/\/[a-z0-9а-яё.-]+(?=[/?#]|$)/i.test(value) ||
    value.length > 2048 ||
    /[\s\\<>"\p{Cf}\p{Cc}]/u.test(value) ||
    /%(?![0-9a-f]{2})|%(?:0[0-9a-f]|1[0-9a-f]|7f)/i.test(value)
  )
    return
  try {
    const url = new URL(value)
    if (url.hostname.length <= 253 && host.test(url.hostname) && !privateSuffix.test(url.hostname))
      return url
  } catch {
    return
  }
}
