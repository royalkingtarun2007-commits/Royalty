/* splash3d.js — Ultra-Fine 60fps Golden Particles & Clean Italiana Wordmark Reveal */

window.RoyaltyTitleCard = (() => {
  const FONT_FAMILY = "'Italiana', 'Bodoni MT', 'Didot', 'Cinzel', Georgia, serif";

  function makePinpointSprite(size, core, halo) {
    const c = document.createElement('canvas');
    c.width = size;
    c.height = size;
    const g = c.getContext('2d');
    const r = size * 0.5;
    const grad = g.createRadialGradient(r, r, 0, r, r, r);
    grad.addColorStop(0.0, core);
    grad.addColorStop(0.22, halo);
    grad.addColorStop(0.58, 'rgba(205, 146, 48, 0.10)');
    grad.addColorStop(1.0, 'rgba(0, 0, 0, 0)');
    g.fillStyle = grad;
    g.fillRect(0, 0, size, size);
    return c;
  }

  function makeSoftBokehSprite(size) {
    const c = document.createElement('canvas');
    c.width = size;
    c.height = size;
    const g = c.getContext('2d');
    const r = size * 0.5;
    // Smooth Gaussian-like out-of-focus orb with zero hard outer ring
    const grad = g.createRadialGradient(r, r, 0, r, r, r);
    grad.addColorStop(0.0, 'rgba(248, 206, 122, 0.16)');
    grad.addColorStop(0.42, 'rgba(218, 158, 64, 0.08)');
    grad.addColorStop(0.75, 'rgba(170, 110, 30, 0.02)');
    grad.addColorStop(1.0, 'rgba(0, 0, 0, 0)');
    g.fillStyle = grad;
    g.fillRect(0, 0, size, size);
    return c;
  }

  function measureTrackedWord(ctx, word, tracking) {
    const chars = Array.from(word);
    if (!chars.length) return { chars, widths: [], totalWidth: 0 };
    const widths = chars.map((ch) => ctx.measureText(ch).width);
    let totalWidth = 0;
    for (let i = 0; i < widths.length; i++) totalWidth += widths[i];
    totalWidth += Math.max(0, chars.length - 1) * tracking;
    return { chars, widths, totalWidth };
  }

  function drawTrackedWord(ctx, word, cx, cy, tracking, mode) {
    const { chars, widths, totalWidth } = measureTrackedWord(ctx, word, tracking);
    let x = cx - totalWidth * 0.5;
    ctx.textAlign = 'left';
    ctx.textBaseline = 'middle';
    for (let i = 0; i < chars.length; i++) {
      if (mode === 'stroke') ctx.strokeText(chars[i], x, cy);
      else ctx.fillText(chars[i], x, cy);
      x += widths[i] + tracking;
    }
    return totalWidth;
  }

  function computeWordLayout(ctx, word, w, h) {
    let fontSize = Math.min(w * 0.15, Math.max(52, h * 0.205));
    let tracking = fontSize * 0.25;
    ctx.font = `400 ${fontSize}px ${FONT_FAMILY}`;
    let measured = measureTrackedWord(ctx, word, tracking);
    const maxW = w * 0.78;
    if (measured.totalWidth > maxW && measured.totalWidth > 0) {
      const ratio = maxW / measured.totalWidth;
      fontSize *= ratio;
      tracking = fontSize * 0.25;
      ctx.font = `400 ${fontSize}px ${FONT_FAMILY}`;
      measured = measureTrackedWord(ctx, word, tracking);
    }
    return {
      fontSize,
      tracking,
      totalWidth: measured.totalWidth,
      cx: w * 0.5,
      cy: h * 0.495,
    };
  }

  function sampleWordTargets(word, w, h, maxCount) {
    const off = document.createElement('canvas');
    off.width = Math.max(200, Math.floor(w));
    off.height = Math.max(120, Math.floor(h));
    const ctx = off.getContext('2d', { willReadFrequently: true });
    if (!ctx) {
      return {
        targets: [],
        layout: { fontSize: 72, tracking: 18, totalWidth: w * 0.5, cx: w * 0.5, cy: h * 0.5 },
      };
    }

    const layout = computeWordLayout(ctx, word, off.width, off.height);
    ctx.clearRect(0, 0, off.width, off.height);
    ctx.font = `400 ${layout.fontSize}px ${FONT_FAMILY}`;
    ctx.fillStyle = '#ffffff';
    ctx.strokeStyle = '#ffffff';
    ctx.lineWidth = Math.max(1.0, layout.fontSize * 0.012);
    ctx.lineJoin = 'round';
    drawTrackedWord(ctx, word, layout.cx, layout.cy, layout.tracking, 'fill');
    drawTrackedWord(ctx, word, layout.cx, layout.cy, layout.tracking, 'stroke');

    const img = ctx.getImageData(0, 0, off.width, off.height).data;
    const step = off.width > 1800 ? 3 : 2;
    const pts = [];
    const yMin = Math.max(0, Math.floor(layout.cy - layout.fontSize * 0.75));
    const yMax = Math.min(off.height - 1, Math.ceil(layout.cy + layout.fontSize * 0.75));
    const xMin = Math.max(0, Math.floor(layout.cx - layout.totalWidth * 0.55));
    const xMax = Math.min(off.width - 1, Math.ceil(layout.cx + layout.totalWidth * 0.55));

    for (let y = yMin; y <= yMax; y += step) {
      for (let x = xMin; x <= xMax; x += step) {
        if (img[(y * off.width + x) * 4 + 3] > 48) {
          pts.push([x, y]);
        }
      }
    }

    let seed = 918273;
    const rand = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return seed / 4294967296;
    };
    for (let i = pts.length - 1; i > 0; i--) {
      const j = Math.floor(rand() * (i + 1));
      const tmp = pts[i];
      pts[i] = pts[j];
      pts[j] = tmp;
    }

    const chosen = pts.slice(0, Math.min(maxCount, pts.length));
    const leftEdge = layout.cx - Math.max(1, layout.totalWidth) * 0.5;
    const spanW = Math.max(1, layout.totalWidth);
    const targets = chosen.map(([x, y]) => ({
      tx: x,
      ty: y,
      nx: Math.max(0, Math.min(1, (x - leftEdge) / spanW)),
    }));

    return { targets, layout };
  }

  // Pre-bake offscreen wordmark, subtle glow halo, and ambient radial backdrop ONCE per resize (0ms per frame!)
  function bakeWordLayers(word, w, h, dpr, layout) {
    // 1. Crisp metallic champagne-gold wordmark canvas (no shadowBlur per frame)
    const wordImg = document.createElement('canvas');
    wordImg.width = w;
    wordImg.height = h;
    const wc = wordImg.getContext('2d');
    wc.font = `400 ${layout.fontSize}px ${FONT_FAMILY}`;

    const topY = layout.cy - layout.fontSize * 0.5;
    const botY = layout.cy + layout.fontSize * 0.5;
    const goldGrad = wc.createLinearGradient(
      layout.cx - layout.totalWidth * 0.28, topY,
      layout.cx + layout.totalWidth * 0.28, botY
    );
    goldGrad.addColorStop(0.0, '#FFF5D6');
    goldGrad.addColorStop(0.28, '#E7C378');
    goldGrad.addColorStop(0.55, '#C49545');
    goldGrad.addColorStop(0.82, '#E1BD71');
    goldGrad.addColorStop(1.0, '#966826');

    wc.fillStyle = goldGrad;
    drawTrackedWord(wc, word, layout.cx, layout.cy, layout.tracking, 'fill');

    // Whisper-thin warm horizon line along the bottom serifs matching luxury reference
    const baseY = layout.cy + layout.fontSize * 0.39;
    const lineGrad = wc.createLinearGradient(layout.cx - layout.totalWidth * 0.44, baseY, layout.cx + layout.totalWidth * 0.44, baseY);
    lineGrad.addColorStop(0.0, 'rgba(244, 206, 124, 0)');
    lineGrad.addColorStop(0.28, 'rgba(244, 206, 124, 0.14)');
    lineGrad.addColorStop(0.50, 'rgba(255, 232, 170, 0.36)');
    lineGrad.addColorStop(0.75, 'rgba(244, 206, 124, 0.16)');
    lineGrad.addColorStop(1.0, 'rgba(244, 206, 124, 0)');
    wc.fillStyle = lineGrad;
    wc.fillRect(layout.cx - layout.totalWidth * 0.44, baseY, layout.totalWidth * 0.88, Math.max(1, 1.1 * dpr));

    // 2. Soft pre-baked glow halo behind the wordmark (eliminates expensive per-frame shadowBlur)
    const haloImg = document.createElement('canvas');
    haloImg.width = w;
    haloImg.height = h;
    const hc = haloImg.getContext('2d');
    hc.font = `400 ${layout.fontSize}px ${FONT_FAMILY}`;
    hc.shadowColor = 'rgba(240, 188, 86, 0.65)';
    hc.shadowBlur = Math.max(16, layout.fontSize * 0.22);
    hc.fillStyle = 'rgba(230, 176, 76, 0.45)';
    drawTrackedWord(hc, word, layout.cx, layout.cy, layout.tracking, 'fill');

    // 3. Static warm background atmosphere layer
    const bgImg = document.createElement('canvas');
    bgImg.width = w;
    bgImg.height = h;
    const bc = bgImg.getContext('2d');
    const haloR = Math.max(w * 0.34, layout.totalWidth * 0.66);
    const bgGrad = bc.createRadialGradient(layout.cx, layout.cy, haloR * 0.03, layout.cx, layout.cy, haloR);
    bgGrad.addColorStop(0.0, 'rgba(218, 160, 66, 0.16)');
    bgGrad.addColorStop(0.45, 'rgba(130, 78, 18, 0.06)');
    bgGrad.addColorStop(1.0, 'rgba(0, 0, 0, 0)');
    bc.fillStyle = bgGrad;
    bc.fillRect(0, 0, w, h);

    bc.save();
    bc.translate(w * 0.5, h * 0.5);
    bc.rotate(-0.44);
    const beam = bc.createLinearGradient(0, -h * 0.24, 0, h * 0.24);
    beam.addColorStop(0.0, 'rgba(0,0,0,0)');
    beam.addColorStop(0.5, 'rgba(182, 122, 34, 0.055)');
    beam.addColorStop(1.0, 'rgba(0,0,0,0)');
    bc.fillStyle = beam;
    bc.fillRect(-w, -h * 0.25, w * 2, h * 0.5);
    bc.restore();

    return { wordImg, haloImg, bgImg };
  }

  function createParticles(targets, w, h, dpr, reduced) {
    let seed = 424242;
    const rand = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return seed / 4294967296;
    };

    const diagAngle = -0.44;
    const cosA = Math.cos(diagAngle);
    const sinA = Math.sin(diagAngle);

    // Precompute trajectory vectors once so per-frame updates use pure arithmetic (zero sqrt/hypot!)
    const particles = targets.map((t, idx) => {
      const inStream = rand() < 0.72;
      let sx;
      let sy;
      if (inStream) {
        const u = (rand() - 0.5) * w * 1.12;
        const v = (rand() - 0.5) * h * 0.30 * (0.35 + rand() * 0.85);
        sx = w * 0.5 + u * cosA - v * sinA;
        sy = h * 0.5 + u * sinA + v * cosA;
      } else {
        sx = rand() * w;
        sy = rand() * h;
      }

      const driftSpeed = (8 + rand() * 18) * dpr;
      const dir = diagAngle + (rand() - 0.5) * 1.0;
      const vx = Math.cos(dir) * driftSpeed;
      const vy = Math.sin(dir) * driftSpeed;
      const delay = reduced ? 0.04 + t.nx * 0.16 : 0.22 + t.nx * 0.58 + rand() * 0.16;
      const dur = reduced ? 0.58 : 1.55 + rand() * 0.45;

      // Exact drift position when flight begins so transition from floating -> gliding is C1 continuous!
      const lx0 = sx + vx * delay;
      const ly0 = sy + vy * delay;
      const dx = t.tx - lx0;
      const dy = t.ty - ly0;
      const len = Math.hypot(dx, dy) || 1;
      const arcAmp = (reduced ? 8 : 26 + rand() * 64) * dpr * (rand() > 0.5 ? 1 : -1);

      return {
        sx,
        sy,
        vx,
        vy,
        lx0,
        ly0,
        dx,
        dy,
        perpX: (-dy / len) * arcAmp,
        perpY: (dx / len) * arcAmp,
        tx: t.tx,
        ty: t.ty,
        delay,
        invDur: 1 / dur,
        // Fine micro-dust sizing (~1.2px - 2.6px core sprite radius at 1x)
        halfDraw: (1.5 + rand() * 2.1) * dpr,
        spriteIdx: idx % 3,
        twinklePhase: rand() * Math.PI * 2,
        twinkleSpeed: 1.6 + rand() * 2.2,
      };
    });

    const ambientCount = reduced ? 48 : 210;
    const ambient = Array.from({ length: ambientCount }, (_, i) => {
      const isBokeh = !reduced && i % 6 === 0;
      const u = (rand() - 0.5) * w * 1.22;
      const v = (rand() - 0.5) * h * (isBokeh ? 0.68 : 0.50);
      const x = rand() < 0.65 ? w * 0.5 + u * cosA - v * sinA : rand() * w;
      const y = rand() < 0.65 ? h * 0.5 + u * sinA + v * cosA : rand() * h;
      return {
        x,
        y,
        vx: (5 + rand() * 11) * dpr * (rand() > 0.2 ? 1 : -0.5),
        vy: (-3 - rand() * 8) * dpr + (rand() - 0.5) * 4 * dpr,
        halfDraw: isBokeh ? (10 + rand() * 24) * dpr : (1.3 + rand() * 1.9) * dpr,
        isBokeh,
        spriteIdx: i % 3,
        alpha: isBokeh ? 0.14 + rand() * 0.18 : 0.25 + rand() * 0.45,
        phase: rand() * Math.PI * 2,
        twinkle: 1.1 + rand() * 1.8,
      };
    });

    return { particles, ambient };
  }

  // Smooth S-curve acceleration + ultra-gentle magnetic deceleration into final letterforms
  function smoothQuint(k) {
    return k * k * k * (k * (k * 6 - 15) + 10);
  }

  function play(appName, lowMotion, onDone) {
    const overlay = document.getElementById('startupOverlay');
    const fxCanvas = document.getElementById('titleFxCanvas');
    const wordCanvas = document.getElementById('titleSplashCanvas');
    if (!overlay || !fxCanvas || !wordCanvas) {
      onDone && onDone();
      return;
    }

    const reduced = !!(
      lowMotion ||
      (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches)
    );
    const word = (String(appName || 'ROYALTY').trim() || 'ROYALTY').toUpperCase();

    const fx = fxCanvas.getContext('2d');
    const ctx = wordCanvas.getContext('2d');
    if (!fx || !ctx) {
      onDone && onDone();
      return;
    }

    // Crisp tiny 18px pinpoint sprites so individual dust motes look fine, clean, and delicate
    const sprites = [
      makePinpointSprite(20, 'rgba(255, 250, 232, 0.96)', 'rgba(246, 208, 122, 0.55)'),
      makePinpointSprite(20, 'rgba(255, 238, 186, 0.94)', 'rgba(226, 170, 68, 0.50)'),
      makePinpointSprite(18, 'rgba(244, 202, 122, 0.90)', 'rgba(188, 124, 38, 0.44)'),
    ];
    const bokehSprite = makeSoftBokehSprite(64);

    let finished = false;
    let cancelled = false;
    let rafId = null;
    let w = 1280;
    let h = 720;
    let dpr = 1;
    let baked = null;
    let particles = [];
    let ambient = [];

    function setupScene() {
      dpr = Math.min(window.devicePixelRatio || 1, 1.75);
      const vw = Math.max(320, window.innerWidth);
      const vh = Math.max(240, window.innerHeight);
      w = Math.floor(vw * dpr);
      h = Math.floor(vh * dpr);
      fxCanvas.width = w;
      fxCanvas.height = h;
      wordCanvas.width = w;
      wordCanvas.height = h;

      const targetCount = reduced ? 360 : 1450;
      const sampled = sampleWordTargets(word, w, h, targetCount);
      baked = bakeWordLayers(word, w, h, dpr, sampled.layout);
      const sys = createParticles(sampled.targets, w, h, dpr, reduced);
      particles = sys.particles;
      ambient = sys.ambient;
    }

    const finish = () => {
      if (finished) return;
      finished = true;
      cancelled = true;
      if (rafId) cancelAnimationFrame(rafId);
      window.removeEventListener('resize', setupScene);
      overlay.classList.add('hidden');
      setTimeout(() => {
        overlay.style.display = 'none';
        onDone && onDone();
      }, 720);
    };

    const skipHandler = () => finish();
    window.addEventListener('keydown', skipHandler, { once: true });
    overlay.addEventListener('click', skipHandler, { once: true });

    const waitForFont = () => {
      if (!document.fonts || !document.fonts.load) return Promise.resolve();
      return Promise.race([
        document.fonts.load('400 72px "Italiana"').catch(() => {}),
        new Promise((r) => setTimeout(r, 340)),
      ]);
    };

    waitForFont().then(() => {
      if (cancelled) return;
      setupScene();
      window.addEventListener('resize', setupScene);

      const totalDuration = reduced ? 1.55 : 4.65;
      const wordRevealStart = reduced ? 0.40 : 1.95;
      const wordRevealEnd = reduced ? 1.00 : 3.05;

      const startTime = performance.now();
      let prevTime = startTime;

      const frame = (now) => {
        if (finished) return;
        const t = (now - startTime) / 1000;
        const dt = Math.min(0.033, Math.max(0.001, (now - prevTime) / 1000));
        prevTime = now;

        const pTotal = Math.min(1, t / totalDuration);
        const revealP = Math.max(0, Math.min(1, (t - wordRevealStart) / Math.max(0.01, wordRevealEnd - wordRevealStart)));
        const wordAlpha = smoothQuint(revealP);
        const fadeInGlobal = Math.min(1, t / 0.45);

        // 1. Background Canvas: pre-baked warm radial glow + ultra-fine floating dust & soft bokeh
        fx.clearRect(0, 0, w, h);
        fx.globalAlpha = 0.45 + wordAlpha * 0.55;
        fx.drawImage(baked.bgImg, 0, 0);

        fx.save();
        fx.globalCompositeOperation = 'lighter';
        const pad = 40 * dpr;
        const wrapW = w + pad * 2;
        const wrapH = h + pad * 2;
        for (let i = 0; i < ambient.length; i++) {
          const a = ambient[i];
          a.x = ((a.x + pad + a.vx * dt) % wrapW + wrapW) % wrapW - pad;
          a.y = ((a.y + pad + a.vy * dt) % wrapH + wrapH) % wrapH - pad;
          const tw = 0.72 + 0.28 * Math.sin(t * a.twinkle + a.phase);
          fx.globalAlpha = a.alpha * tw * fadeInGlobal;
          const hd = a.halfDraw;
          const sp = a.isBokeh ? bokehSprite : sprites[a.spriteIdx];
          fx.drawImage(sp, a.x - hd, a.y - hd, hd * 2, hd * 2);
        }
        fx.restore();

        // 2. Foreground Canvas: clean pre-baked halo + crisp Italiana wordmark + converging fine golden dust
        ctx.clearRect(0, 0, w, h);

        if (wordAlpha > 0.005) {
          ctx.globalAlpha = wordAlpha * 0.65;
          ctx.drawImage(baked.haloImg, 0, 0);
          ctx.globalAlpha = wordAlpha;
          ctx.drawImage(baked.wordImg, 0, 0);
        }

        // Smoothly fade settled particles into the crisp metallic strokes so the final logo is spotless & clean
        const settledFade = Math.max(0.04, 1 - wordAlpha * 0.94);
        ctx.save();
        ctx.globalCompositeOperation = 'lighter';
        for (let i = 0; i < particles.length; i++) {
          const pt = particles[i];
          let px;
          let py;
          let lockRatio = 0;

          if (t <= pt.delay) {
            px = pt.sx + pt.vx * t;
            py = pt.sy + pt.vy * t;
          } else {
            const rawK = (t - pt.delay) * pt.invDur;
            if (rawK >= 1) {
              px = pt.tx;
              py = pt.ty;
              lockRatio = 1;
            } else {
              const k = smoothQuint(rawK);
              lockRatio = k;
              const arc = Math.sin(k * Math.PI) * (1 - k * 0.45);
              px = pt.lx0 + pt.dx * k + pt.perpX * arc;
              py = pt.ly0 + pt.dy * k + pt.perpY * arc;
            }
          }

          const tw = 0.75 + 0.25 * Math.sin(t * pt.twinkleSpeed + pt.twinklePhase);
          const alpha = fadeInGlobal * tw * (lockRatio > 0.85 ? settledFade : 1.0);
          if (alpha <= 0.015) continue;

          const hd = pt.halfDraw * (1.12 - lockRatio * 0.34);
          ctx.globalAlpha = alpha;
          ctx.drawImage(sprites[pt.spriteIdx], px - hd, py - hd, hd * 2, hd * 2);
        }
        ctx.restore();

        if (pTotal >= 1) {
          finish();
          return;
        }
        rafId = requestAnimationFrame(frame);
      };

      rafId = requestAnimationFrame(frame);
    });
  }

  return { play };
})();
