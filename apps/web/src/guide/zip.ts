/** A tiny .zip writer (stored, no compression), so 「全部下載」 is one download and one browser prompt at most. */
const TABLE = Uint32Array.from({ length: 256 }, (_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c >>> 0
})
function crc32(b: Uint8Array): number {
  let c = 0xffffffff
  for (let i = 0; i < b.length; i++) c = TABLE[(c ^ b[i]) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}

export function zip(files: { name: string; data: Uint8Array }[], when = new Date()): Blob {
  const enc = new TextEncoder()
  const time = (when.getHours() << 11) | (when.getMinutes() << 5) | (when.getSeconds() >> 1)
  const date = ((when.getFullYear() - 1980) << 9) | ((when.getMonth() + 1) << 5) | when.getDate()
  const parts: BlobPart[] = [], central: BlobPart[] = []
  let offset = 0, centralSize = 0
  for (const f of files) {
    const name = enc.encode(f.name), crc = crc32(f.data)
    // The fields a local header and a central-directory entry share, from "version needed" to "extra length".
    const shared = new DataView(new ArrayBuffer(26))
    shared.setUint16(0, 20, true); shared.setUint16(2, 0x0800, true); shared.setUint16(4, 0, true)
    shared.setUint16(6, time, true); shared.setUint16(8, date, true); shared.setUint32(10, crc, true)
    shared.setUint32(14, f.data.length, true); shared.setUint32(18, f.data.length, true)
    shared.setUint16(22, name.length, true); shared.setUint16(24, 0, true)
    parts.push(new Uint8Array([0x50, 0x4b, 3, 4]), shared.buffer, name, f.data as Uint8Array<ArrayBuffer>)
    const tail = new DataView(new ArrayBuffer(14))
    tail.setUint32(10, offset, true)
    central.push(new Uint8Array([0x50, 0x4b, 1, 2, 20, 0]), shared.buffer, tail.buffer, name)
    offset += 30 + name.length + f.data.length
    centralSize += 46 + name.length
  }
  const end = new DataView(new ArrayBuffer(22))
  end.setUint32(0, 0x06054b50, true); end.setUint16(8, files.length, true); end.setUint16(10, files.length, true)
  end.setUint32(12, centralSize, true); end.setUint32(16, offset, true)
  return new Blob([...parts, ...central, end.buffer], { type: 'application/zip' })
}
