// Make a small JPEG (long side 192px) from a photo. Only this tiny copy is sent to the server.
export async function toSmallJpeg(source) {
  const blob = typeof source === 'string' ? await (await fetch(source)).blob() : source;
  if (!blob.type.startsWith('image/')) throw new Error('Please choose an image file.');
  if (blob.size > 25 * 1024 * 1024) throw new Error('That image is too large (max 25 MB).');
  let bmp;
  try { bmp = await createImageBitmap(blob, { imageOrientation: 'from-image' }); }
  catch {
    const img = new Image();
    img.src = URL.createObjectURL(blob);
    await img.decode();
    bmp = img;
  }
  const s = Math.min(1, 192 / Math.max(bmp.width, bmp.height));
  const w = Math.max(8, Math.round(bmp.width * s)), h = Math.max(8, Math.round(bmp.height * s));
  const canvas = document.createElement('canvas');
  canvas.width = w; canvas.height = h;
  const ctx = canvas.getContext('2d');
  ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, w, h);
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(bmp, 0, 0, w, h);
  if (bmp.close) bmp.close();
  return canvas.toDataURL('image/jpeg', 0.85);
}
