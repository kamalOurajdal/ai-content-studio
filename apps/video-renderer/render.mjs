import { readFile, stat } from 'node:fs/promises';
import { dirname, extname, isAbsolute, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { bundle } from '@remotion/bundler';
import { renderMedia, selectComposition } from '@remotion/renderer';

export function validate(spec) {
  const size = (n, limit) => Number.isInteger(n) && n > 0 && n <= limit;
  if (
    spec.schemaVersion !== 1 ||
    !size(spec.width, 2160) ||
    !size(spec.height, 3840) ||
    spec.width % 2 ||
    spec.height % 2 ||
    !size(spec.fps, 60) ||
    typeof spec.title !== 'string' ||
    spec.title.length > 200 ||
    !Array.isArray(spec.scenes) ||
    spec.scenes.length < 1 ||
    spec.scenes.length > 30
  ) {
    throw new Error('Invalid composition specification');
  }
  let frames = 0;
  for (const scene of spec.scenes) {
    if (
      !size(scene.durationFrames, 18000) ||
      scene.startFrame !== frames ||
      !Number.isSafeInteger(scene.seed) ||
      typeof scene.title !== 'string' ||
      scene.title.length > 120 ||
      typeof scene.narration !== 'string' ||
      (scene.clip !== undefined && !/^[a-zA-Z0-9_-]{1,80}\.mp4$/.test(scene.clip))
    ) {
      throw new Error('Invalid scene timing or content');
    }
    frames += scene.durationFrames;
  }
  if (
    frames > 5 * 60 * spec.fps ||
    !Array.isArray(spec.captions) ||
    spec.captions.length > 2000 ||
    spec.captions.some(
      (c) =>
        typeof c.text !== 'string' ||
        c.text.length > 800 ||
        !Number.isInteger(c.startFrame) ||
        !Number.isInteger(c.endFrame) ||
        c.startFrame < 0 ||
        c.endFrame > frames ||
        c.endFrame <= c.startFrame,
    )
  ) {
    throw new Error('Invalid caption or composition duration');
  }
  return frames;
}

const [input, output] = process.argv.slice(2);
if (!input || !output || !isAbsolute(input) || !isAbsolute(output) || extname(output) !== '.mp4') {
  throw new Error('Usage: node render.mjs /absolute/composition.json /absolute/visual.mp4');
}
if ((await stat(input)).size > 1048576) throw new Error('Composition exceeds 1 MiB');
const spec = JSON.parse(await readFile(input, 'utf8'));
validate(spec);
const root = dirname(fileURLToPath(import.meta.url));
const serveUrl = await bundle({
  entryPoint: join(root, 'src/index.tsx'),
  publicDir: spec.scenes.some((s) => s.clip) ? join(dirname(input), 'shots') : undefined,
});
const browserExecutable = process.env.CHROME_BIN || undefined;
const inputProps = { spec };
const composition = await selectComposition({
  serveUrl,
  id: 'StudioAtlas',
  inputProps,
  browserExecutable,
});
await renderMedia({
  composition,
  serveUrl,
  inputProps,
  browserExecutable,
  outputLocation: output,
  codec: 'h264',
  pixelFormat: 'yuv420p',
  colorSpace: 'bt709',
  muted: true,
  crf: 18,
  concurrency: Number(process.env.RENDER_CONCURRENCY || 2),
  overwrite: true,
});
