import React from 'react';
import lunarMap from '../textures/lunar.png';
import earthMap from '../textures/earth.png';
import {
  AbsoluteFill,
  OffthreadVideo,
  Loop,
  staticFile,
  Composition,
  Sequence,
  interpolate,
  registerRoot,
  useCurrentFrame,
} from 'remotion';

type Scene = {
  id: string;
  clip?: string;
  title: string;
  narration: string;
  seed: number;
  variant: string;
  startFrame: number;
  durationFrames: number;
};
type Caption = { text: string; startFrame: number; endFrame: number };
type Spec = {
  schemaVersion: 1;
  title: string;
  width: number;
  height: number;
  fps: number;
  scenes: Scene[];
  captions: Caption[];
  words?: Caption[];
  captionStyle?: string;
};
const starter: Spec = {
  schemaVersion: 1,
  title: 'Lunar motion',
  width: 1080,
  height: 1920,
  fps: 30,
  scenes: [
    {
      id: 'opening',
      title: 'A familiar face',
      narration: '',
      seed: 10,
      variant: 'orbit',
      startFrame: 0,
      durationFrames: 90,
    },
  ],
  captions: [],
};
const rand = (n: number) => {
  const x = Math.sin(n * 123.456) * 43758.5453;
  return x - Math.floor(x);
};
const stars = Array.from({ length: 170 }, (_, i) => [
  rand(i + 2) * 1080,
  rand(i + 220) * 1920,
  rand(i + 470) * 1.8 + 0.7,
]);
function Plate({ scene, index, lunar }: { scene: Scene; index: number; lunar: boolean }) {
  const frame = useCurrentFrame(),
    t = frame / scene.durationFrames,
    angle = t * 2.5 + index * 0.92 + (scene.seed % 113) / 113;
  const far = scene.variant === 'surface';
  const mx = 540 + Math.cos(angle) * (far ? 70 : 260),
    my = 890 + Math.sin(angle) * (far ? 70 : 160),
    radius = far ? 310 : 165;
  return (
    <svg viewBox="0 0 1080 1920" width="100%" height="100%" style={{ background: '#0a1421' }}>
      <defs>
        <radialGradient id="bg">
          <stop stopColor="#233747" />
          <stop offset="1" stopColor="#08111d" />
        </radialGradient>
        <radialGradient id="moon" cx=".26" cy=".27" r=".77">
          <stop stopColor="#f1e6ce" />
          <stop offset=".56" stopColor="#b8ad99" />
          <stop offset=".8" stopColor="#746f6a" />
          <stop offset="1" stopColor="#202a33" />
        </radialGradient>
        <radialGradient id="earth" cx=".3" cy=".23" r=".79">
          <stop stopColor="#9dc6d3" />
          <stop offset=".48" stopColor="#498aa1" />
          <stop offset=".84" stopColor="#24465f" />
          <stop offset="1" stopColor="#162535" />
        </radialGradient>
        <clipPath id="moonclip">
          <circle r={radius} />
        </clipPath>
      </defs>
      <rect width="1080" height="1920" fill="url(#bg)" />
      {stars.map(([x, y, r], i) => (
        <circle key={i} cx={x} cy={y} r={r} fill="#d0d9db" opacity={0.35 + rand(i + 22) * 0.55} />
      ))}
      {[200, 310, 420, 550, 710].map((r) => (
        <circle key={r} cx="540" cy="880" r={r} stroke="#526673" strokeOpacity=".45" fill="none" />
      ))}
      <g stroke="#648391" opacity=".7">
        {Array.from({ length: 96 }, (_, i) => (
          <line
            key={i}
            x1="540"
            x2="540"
            y1="456"
            y2={i % 4 ? 463 : 471}
            transform={'rotate(' + i * 3.75 + ' 540 880)'}
          />
        ))}
      </g>
      <ellipse
        cx="540"
        cy="880"
        rx="395"
        ry={far ? 230 : 176}
        fill="none"
        stroke="#dcac71"
        strokeWidth="2"
        strokeDasharray="6 10"
        transform="rotate(-16 540 880)"
      />
      {lunar && (index === 1 || index === 2) ? (
        <g>
          <ellipse
            cx="540"
            cy="880"
            rx="264"
            ry="263"
            fill="none"
            stroke="#c3a47c"
            strokeWidth="3"
            strokeDasharray="8 10"
          />
          <g transform="translate(540 880)" stroke="#e6cb9b" fill="#56626a" strokeWidth="4">
            <rect x="-51" y="-45" width="102" height="96" rx="14" />
            <rect x="-56" y="-59" width="112" height="18" rx="5" />
            <text
              x="0"
              y="96"
              textAnchor="middle"
              stroke="none"
              fill="#d1d5cb"
              fontSize="27"
              letterSpacing="3"
            >
              CHAIR
            </text>
          </g>
          <g transform={'rotate(' + (-95 + t * 360) + ' 540 880)'}>
            <line
              x1="540"
              y1="646"
              x2="540"
              y2="813"
              stroke="#91b4c2"
              strokeWidth="3"
              strokeDasharray="9 10"
            />
            <circle cx="540" cy="616" r="30" stroke="#efcc8b" fill="#8e785b" strokeWidth="3" />
            <path d="M 526 642 L 540 663 L 554 642" fill="#edc78b" />
          </g>
        </g>
      ) : (
        <g>
          <image
            href={earthMap}
            x={540 - (far ? 80 : 151)}
            y={880 - (far ? 80 : 151)}
            width={far ? 160 : 302}
            height={far ? 160 : 302}
          />
          <image
            href={lunarMap}
            x={mx - radius}
            y={my - radius}
            width={radius * 2}
            height={radius * 2}
          />
        </g>
      )}
      <g fontFamily="DejaVu Sans, sans-serif">
        <circle cx="83" cy="80" r="10" fill="#e9b26a" />
        <text x="110" y="91" fill="#e8e9df" fontSize="31" letterSpacing="3">
          {lunar ? 'THE OBSERVATORY' : 'NIGHT ARCHIVE'}
        </text>
        <line x1="72" x2="1008" y1="122" y2="122" stroke="#6b7a81" />
        <text x="74" y="250" fill="#e6b170" fontSize="28" letterSpacing="4">
          {lunar ? 'LUNAR MOTION' : 'FICTIONAL VIGNETTE'}
        </text>
        <foreignObject x="70" y="280" width="940" height="245">
          <div
            style={{
              color: '#f5f0e6',
              font: '80px/1.08 Georgia,serif',
              opacity: interpolate(frame, [0, 12], [0.45, 1], { extrapolateRight: 'clamp' }),
            }}
          >
            {scene.title}
          </div>
        </foreignObject>
        <line x1="75" x2="1005" y1="1330" y2="1330" stroke="#82949d" />
        <text x="75" y="1306" fill="#b6c8ce" fontSize="26" letterSpacing="3">
          {scene.variant.toUpperCase()}
        </text>
      </g>
    </svg>
  );
}
function Movie({ spec }: { spec: Spec }) {
  const frame = useCurrentFrame(),
    caption = spec.captions.find((c) => frame >= c.startFrame && frame < c.endFrame);
  const lunar = /moon|lunar/i.test(spec.title);
  const words =
    caption &&
    spec.words?.filter(
      (w) => w.startFrame >= caption.startFrame && w.startFrame < caption.endFrame,
    );
  return (
    <AbsoluteFill style={{ background: '#0a1421' }}>
      {spec.scenes.map((scene, i) => (
        <Sequence key={scene.id} from={scene.startFrame} durationInFrames={scene.durationFrames}>
          {scene.clip ? (
            <Loop durationInFrames={4 * spec.fps}>
              <OffthreadVideo
                src={staticFile(scene.clip)}
                muted
                style={{ width: '100%', height: '100%', objectFit: 'cover' }}
              />
            </Loop>
          ) : (
            <Plate scene={scene} index={i} lunar={lunar} />
          )}
        </Sequence>
      ))}
      <div
        style={{
          position: 'absolute',
          left: '9%',
          right: '9%',
          bottom: '18%',
          textAlign: 'center',
          fontFamily: 'DejaVu Sans,sans-serif',
          fontSize: spec.width * 0.059,
          fontWeight: 700,
          color: '#f6f3e9',
          textShadow: '0 2px 8px #101924',
        }}
      >
        {words?.length
          ? words.map((w, i) => (
              <React.Fragment key={w.startFrame}>
                {i > 0 ? ' ' : ''}
                <span
                  style={{
                    color: (
                      spec.captionStyle === 'karaoke'
                        ? w.startFrame <= frame
                        : w.startFrame <= frame && frame < w.endFrame
                    )
                      ? '#f0c88f'
                      : undefined,
                  }}
                >
                  {w.text}
                </span>
              </React.Fragment>
            ))
          : caption?.text}
      </div>
    </AbsoluteFill>
  );
}
const Root = () => (
  <Composition
    id="StudioAtlas"
    component={Movie}
    defaultProps={{ spec: starter }}
    width={1080}
    height={1920}
    fps={30}
    durationInFrames={90}
    calculateMetadata={({ props }) => ({
      width: props.spec.width,
      height: props.spec.height,
      fps: props.spec.fps,
      durationInFrames: props.spec.scenes.reduce((n, s) => n + s.durationFrames, 0),
    })}
  />
);
registerRoot(Root);
