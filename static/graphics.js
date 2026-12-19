/* graphics.js - ROYALTY Deep Space Atmospheric Engine, Knowledge Constellation & SVG Telemetry */

window.RoyaltyGraphics = (() => {
  const prefersReduced = () =>
    window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // Deterministic 2D hash & multi-octave fBM value noise for realistic nebulae, craters & terrain
  function hash2(ix, iy) {
    const n = Math.sin(ix * 127.1 + iy * 311.7) * 43758.5453123;
    return n - Math.floor(n);
  }
  function smoothNoise(x, y) {
    const ix = Math.floor(x), iy = Math.floor(y);
    const fx = x - ix, fy = y - iy;
    const ux = fx * fx * (3 - 2 * fx);
    const uy = fy * fy * (3 - 2 * fy);
    const a = hash2(ix, iy);
    const b = hash2(ix + 1, iy);
    const c = hash2(ix, iy + 1);
    const d = hash2(ix + 1, iy + 1);
    return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy;
  }
  function fbm(x, y, octaves = 5) {
    let val = 0, amp = 0.5, freq = 1;
    for (let i = 0; i < octaves; i++) {
      val += amp * smoothNoise(x * freq, y * freq);
      freq *= 2.03;
      amp *= 0.5;
    }
    return val;
  }

  // ---------------- High-Detail Deep-Space & 3D Shaded Alpine Terrain Engine ----------------
  class AuroraEngine {
    constructor(canvas) {
      this.canvas = canvas;
      this.ctx = canvas.getContext('2d', { alpha: true });
      this.state = 'idle'; // idle | thinking | listening | speaking
      this.voiceLevel = 0;
      this.errorUntil = 0;
      this.marketPct = 0;
      this.privacy = false;
      this.light = false;
      this.staticMode = false;
      this.backdrop = 'cosmic';
      this.mx = 0;
      this.my = 0;
      this.mxSmooth = 0;
      this.mySmooth = 0;
      this.phase = 0;
      this.speedCur = 1;
      this.brightCur = 1;
      this.lastTs = performance.now();
      this.rafId = null;

      // Multi-magnitude deep-space starfield + galactic band clusters
      const colors = ['255,248,236', '214,228,255', '255,222,168', '240,244,255'];
      this.stars = Array.from({ length: 420 }, (_, i) => {
        const tier = i % 37 === 0 ? 2 : (i % 7 === 0 ? 1 : 0);
        // Concentrate extra micro-stars along the diagonal galactic band
        const inBand = i % 3 === 0;
        const bx = hash2(i + 1.3, 9.7);
        const by = inBand
          ? Math.max(0.02, Math.min(0.84, 0.56 - (bx - 0.5) * 0.42 + (hash2(i * 2.1, 4.4) - 0.5) * 0.24))
          : hash2(i + 7.1, 3.3) * 0.86;
        return {
          x: bx,
          y: by,
          r: tier === 2 ? 1.5 + (i % 3) * 0.35 : (tier === 1 ? 0.85 + (i % 3) * 0.22 : 0.35 + (i % 4) * 0.16),
          tw: i * 0.71,
          twSpd: 0.35 + (i % 6) * 0.16,
          depth: 0.08 + tier * 0.22 + (i % 5) * 0.06,
          col: colors[i % colors.length],
          flare: i % 52 === 0,
          baseA: tier === 2 ? 0.90 : (tier === 1 ? 0.58 : 0.32),
        };
      });

      // Offscreen high-res galactic nebula, tilted luminous spiral galaxy & valley fog strip
      this.nebulaTex = this._buildNebulaTexture();
      this.galaxyTex = this._buildSpiralGalaxyTexture(380);
      this.mistTex = this._buildValleyMistTexture();

      // Visibly rising golden micro-embers + periodic shooting stars
      this.motes = Array.from({ length: 56 }, (_, i) => ({
        x: hash2(i, 41.2),
        y: hash2(i, 88.6),
        r: 0.75 + (i % 4) * 0.35,
        vx: (i % 2 === 0 ? 1 : -1) * (0.002 + (i % 4) * 0.0012),
        vy: -0.007 - (i % 5) * 0.0022,
        ph: i * 0.9,
        depth: 0.35 + (i % 4) * 0.22,
      }));
      this.meteors = [];
      this.nextMeteorAt = 1.4;

      this.terrainCache = null;

      window.addEventListener('resize', () => this.resize());
      window.addEventListener('mousemove', e => {
        this.mx = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 2;
        this.my = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * 2;
      }, { passive: true });
      document.addEventListener('visibilitychange', () => {
        if (!document.hidden) {
          this.lastTs = performance.now();
          this.ensureLoop();
        }
      });

      this.resize();
      this.drawFrame(0);
      this.ensureLoop();
    }

    _buildNebulaTexture() {
      const W = 900, H = 540;
      const c = document.createElement('canvas');
      c.width = W; c.height = H;
      const ctx = c.getContext('2d');
      const img = ctx.createImageData(W, H);
      const d = img.data;
      for (let y = 0; y < H; y++) {
        const ny = y / H;
        for (let x = 0; x < W; x++) {
          const nx = x / W;
          // Diagonal cosmic dust lane sweeping smoothly across deep space
          const bandDist = Math.abs((ny - 0.50) + (nx - 0.52) * 0.36);
          const coreGlow = Math.exp(-((nx - 0.78) ** 2 * 4.2 + (ny - 0.26) ** 2 * 5.8));
          const bandMask = Math.exp(-bandDist * bandDist * 8.5);

          // Multi-scale crisp filament turbulence + dark molecular dust rifts
          const warpX = fbm(nx * 3.8 + 0.7, ny * 3.6 + 1.3, 4);
          const warpY = fbm(nx * 4.0 + 4.4, ny * 3.9 + 2.1, 4);
          const cloud = fbm(nx * 5.6 + warpX * 1.9, ny * 5.0 + warpY * 1.6, 5);
          const fineFil = 1 - Math.abs(fbm(nx * 14.0 + warpX * 2.5, ny * 13.0 + warpY * 2.2, 4) * 2 - 1);
          const dustRift = Math.max(0, fbm(nx * 9.2 + 2.8, ny * 8.8 + 6.1, 4) - 0.50) * 3.1;

          const baseLum = Math.max(0, (cloud * 0.50 + Math.pow(fineFil, 1.45) * 0.52 - 0.34) * (0.30 + bandMask * 0.85 + coreGlow * 0.90));
          const lit = Math.max(0, baseLum * (1 - Math.min(0.88, dustRift * (0.5 + bandMask * 0.85))));

          // Subtle micro-specks of unresolved galactic starlight inside bright filaments
          const grain = hash2(x * 0.73, y * 0.91) > 0.992 && lit > 0.14 ? 0.55 : 0;

          const goldMix = Math.max(0, Math.min(1, (bandMask * 0.55 + coreGlow * 0.95) * (0.45 + cloud * 0.75)));
          const indigoMix = Math.max(0, 1 - goldMix);

          const r = Math.min(255, lit * (goldMix * 238 + indigoMix * 68) + grain * 255);
          const g = Math.min(255, lit * (goldMix * 168 + indigoMix * 92) + grain * 230);
          const b = Math.min(255, lit * (goldMix * 98 + indigoMix * 158) + grain * 195);
          const a = Math.min(230, lit * 192 + grain * 220);

          const idx = (y * W + x) * 4;
          d[idx] = r; d[idx + 1] = g; d[idx + 2] = b; d[idx + 3] = a;
        }
      }
      ctx.putImageData(img, 0, 0);
      return c;
    }

    _buildSpiralGalaxyTexture(size) {
      const c = document.createElement('canvas');
      c.width = size; c.height = size;
      const ctx = c.getContext('2d');
      const cx = size * 0.5, cy = size * 0.5;

      // Luminous golden galactic bulge core
      const bulge = ctx.createRadialGradient(cx, cy, 0, cx, cy, size * 0.38);
      bulge.addColorStop(0, 'rgba(255, 246, 224, 0.95)');
      bulge.addColorStop(0.14, 'rgba(246, 206, 132, 0.56)');
      bulge.addColorStop(0.36, 'rgba(178, 128, 72, 0.20)');
      bulge.addColorStop(0.68, 'rgba(92, 108, 152, 0.06)');
      bulge.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = bulge;
      ctx.fillRect(0, 0, size, size);

      // Two logarithmic spiral star-forming arms made of fine pinpoint stardust & golden starlight
      for (let i = 0; i < 1600; i++) {
        const arm = i % 2;
        const t = Math.pow(hash2(i * 1.1, 3.7), 0.75);
        const radius = (0.04 + t * 0.44) * size;
        const spiralAng = t * Math.PI * 3.1 + arm * Math.PI;
        const spread = (hash2(i * 2.3, 8.9) - 0.5) * (0.35 + t * 0.45);
        const a = spiralAng + spread;
        const px = cx + Math.cos(a) * radius;
        const py = cy + Math.sin(a) * radius; // scaled on drawFrame for smooth elliptical 3D rotation
        const sz = hash2(i, 19.3) > 0.88 ? 1.25 : 0.65;
        const alpha = (1 - t * 0.85) * (0.22 + hash2(i, 7.2) * 0.55);
        const isBlueKnot = t > 0.38 && hash2(i, 31.1) > 0.62;
        ctx.fillStyle = isBlueKnot
          ? `rgba(186, 212, 255, ${alpha.toFixed(3)})`
          : `rgba(255, 226, 168, ${alpha.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(px, py, sz, 0, Math.PI * 2);
        ctx.fill();
      }
      return c;
    }

    _buildValleyMistTexture() {
      const W = 640, H = 140;
      const c = document.createElement('canvas');
      c.width = W; c.height = H;
      const ctx = c.getContext('2d');
      const img = ctx.createImageData(W, H);
      const d = img.data;
      for (let y = 0; y < H; y++) {
        const ny = y / H;
        const vertEnv = Math.sin(ny * Math.PI) * Math.sin(ny * Math.PI);
        for (let x = 0; x < W; x++) {
          const nx = x / W;
          // Seamless horizontally tileable cloud noise
          const angle = nx * Math.PI * 2;
          const cx = Math.cos(angle) * 1.8 + 4.0;
          const cy = Math.sin(angle) * 1.8 + 4.0;
          const n = fbm(cx + ny * 1.4, cy + ny * 2.2, 4);
          const dens = Math.max(0, n - 0.36) * 1.8 * vertEnv;
          const idx = (y * W + x) * 4;
          d[idx] = Math.min(255, 196 * dens);
          d[idx + 1] = Math.min(255, 165 * dens);
          d[idx + 2] = Math.min(255, 132 * dens);
          d[idx + 3] = Math.min(125, dens * 110);
        }
      }
      ctx.putImageData(img, 0, 0);
      return c;
    }

    _buildTerrainCache(w, h) {
      const tw = Math.min(1600, Math.max(720, Math.floor(w)));
      const th = Math.max(120, Math.floor(h * 0.26));
      const c = document.createElement('canvas');
      c.width = tw;
      c.height = th;
      const ctx = c.getContext('2d');

      // Subtle atmospheric golden horizon glow behind distant ridges
      const hg = ctx.createLinearGradient(0, th * 0.05, 0, th * 0.85);
      hg.addColorStop(0, 'rgba(0,0,0,0)');
      hg.addColorStop(0.55, 'rgba(176, 128, 58, 0.14)');
      hg.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = hg;
      ctx.fillRect(0, 0, tw, th);

      // 3 smooth, low obsidian mountain silhouette layers (matching reference horizon aesthetic)
      const layers = [
        { seed: 2.3, freq: 2.8, baseY: 0.44, amp: 0.28, topCol: 'rgba(26, 22, 20, 0.78)', botCol: 'rgba(8, 9, 12, 0.92)', rimA: 0.18 },
        { seed: 6.7, freq: 4.1, baseY: 0.58, amp: 0.26, topCol: 'rgba(16, 15, 16, 0.92)', botCol: 'rgba(5, 6, 9, 0.98)', rimA: 0.28 },
        { seed: 12.1, freq: 5.5, baseY: 0.74, amp: 0.20, topCol: 'rgba(9, 10, 13, 0.98)', botCol: 'rgba(3, 4, 6, 1)', rimA: 0.36 },
      ];

      layers.forEach((L, li) => {
        const pts = [];
        const steps = 220;
        for (let i = 0; i <= steps; i++) {
          const u = i / steps;
          const roll = fbm(u * L.freq + L.seed, L.seed * 0.4, 4);
          const ridge = 1 - Math.abs(fbm(u * L.freq * 1.9 + L.seed * 1.7, 0.6, 4) * 2 - 1);
          const centerDip = li === 2 ? 0.10 * Math.exp(-Math.pow((u - 0.5) * 3.0, 2)) : 0;
          const hVal = roll * 0.58 + ridge * 0.42;
          const y = th * (L.baseY - (hVal - 0.36) * L.amp + centerDip);
          pts.push([u * tw, Math.max(8, Math.min(th - 2, y))]);
        }

        ctx.beginPath();
        ctx.moveTo(0, th);
        pts.forEach(([x, y]) => ctx.lineTo(x, y));
        ctx.lineTo(tw, th);
        ctx.closePath();
        const grad = ctx.createLinearGradient(0, th * 0.15, 0, th);
        grad.addColorStop(0, L.topCol);
        grad.addColorStop(1, L.botCol);
        ctx.fillStyle = grad;
        ctx.fill();

        // Delicate golden horizon rim along upper-right lit crests
        for (let i = 1; i < pts.length; i++) {
          const [x0, y0] = pts[i - 1], [x1, y1] = pts[i];
          const slope = y1 - y0;
          const sunFacing = Math.max(0.10, Math.min(1, 0.45 + (x1 / tw) * 0.35 + slope * 0.14));
          ctx.beginPath();
          ctx.moveTo(x0, y0);
          ctx.lineTo(x1, y1);
          ctx.strokeStyle = `rgba(232, 188, 108, ${(L.rimA * sunFacing).toFixed(3)})`;
          ctx.lineWidth = 1.15;
          ctx.stroke();
        }
      });

      this.terrainCache = c;
    }

    resize() {
      const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      this.w = Math.max(320, window.innerWidth);
      this.h = Math.max(240, window.innerHeight);
      const scale = Math.max(0.75, dpr * 0.85);
      this.canvas.width = Math.floor(this.w * scale);
      this.canvas.height = Math.floor(this.h * scale);
      this.ctx.setTransform(scale, 0, 0, scale, 0, 0);
      this._buildTerrainCache(this.w, this.h);
      if (this.staticMode) this.drawFrame(0);
    }

    _normalizeBackdrop(backdrop) {
      const b = String(backdrop || 'cosmic').toLowerCase();
      if (b === 'aurora' || b === 'dots' || b === 'lines' || b === 'plain') return 'cosmic';
      return ['cosmic', 'nature', 'ocean', 'royal'].includes(b) ? b : 'cosmic';
    }

    configure({ staticMode, light, privacy, backdrop }) {
      this.staticMode = !!staticMode || prefersReduced();
      this.light = !!light;
      this.privacy = !!privacy;
      this.backdrop = this._normalizeBackdrop(backdrop);
      if (this.staticMode) this.drawFrame(this.phase);
      this.ensureLoop();
    }

    setState(state) { this.state = state || 'idle'; }
    setVoiceLevel(lvl) { this.voiceLevel = Math.max(0, Math.min(1, lvl || 0)); }
    triggerError() { this.errorUntil = performance.now() + 2000; }
    setMarketMood(pct) { this.marketPct = Number(pct) || 0; }

    ensureLoop() {
      if (this.rafId || document.hidden || this.staticMode) return;
      const tick = now => {
        this.rafId = null;
        if (document.hidden || this.staticMode) return;
        const dt = Math.min(0.1, (now - this.lastTs) / 1000);
        this.lastTs = now;
        this.drawFrame(dt);
        this.rafId = requestAnimationFrame(tick);
      };
      this.rafId = requestAnimationFrame(tick);
    }

    _drawNatureScene(ctx, w, h, t, dt) {
      const sky = ctx.createLinearGradient(0, 0, w * 0.25, h);
      if (this.light) {
        sky.addColorStop(0, '#EDF5EE');
        sky.addColorStop(0.48, '#DCEBDF');
        sky.addColorStop(1, '#C5DEC9');
      } else {
        sky.addColorStop(0, '#04120B');
        sky.addColorStop(0.45, '#071D13');
        sky.addColorStop(0.82, '#0A2518');
        sky.addColorStop(1, '#030B07');
      }
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, w, h);

      // Diagonal drifting canopy light beams
      ctx.save();
      ctx.globalCompositeOperation = this.light ? 'soft-light' : 'screen';
      for (let i = 0; i < 4; i++) {
        const bx = w * (0.14 + i * 0.24) + Math.sin(t * 0.18 + i * 1.7) * 42 + this.mxSmooth * (8 + i * 3);
        const beamGrad = ctx.createLinearGradient(bx, 0, bx + w * 0.18, h * 0.92);
        if (this.light) {
          beamGrad.addColorStop(0, 'rgba(255, 245, 200, 0.42)');
          beamGrad.addColorStop(0.55, 'rgba(182, 224, 178, 0.16)');
          beamGrad.addColorStop(1, 'rgba(255, 255, 255, 0)');
        } else {
          beamGrad.addColorStop(0, 'rgba(124, 212, 160, 0.14)');
          beamGrad.addColorStop(0.55, 'rgba(72, 165, 118, 0.06)');
          beamGrad.addColorStop(1, 'rgba(0, 0, 0, 0)');
        }
        ctx.fillStyle = beamGrad;
        ctx.beginPath();
        ctx.moveTo(bx - w * 0.05, 0);
        ctx.lineTo(bx + w * 0.09, 0);
        ctx.lineTo(bx + w * 0.28, h);
        ctx.lineTo(bx + w * 0.04, h);
        ctx.closePath();
        ctx.fill();
      }
      ctx.restore();

      // Layered misty forest ridges
      const ridgePalette = this.light
        ? ['rgba(124, 162, 134, 0.46)', 'rgba(84, 128, 96, 0.62)', 'rgba(48, 92, 62, 0.78)']
        : ['rgba(13, 46, 30, 0.72)', 'rgba(9, 34, 22, 0.88)', 'rgba(4, 18, 11, 0.98)'];
      ridgePalette.forEach((col, li) => {
        ctx.beginPath();
        const baseY = h * (0.68 + li * 0.085);
        const amp = h * (0.075 - li * 0.012);
        const spd = (li + 1) * 0.08;
        ctx.moveTo(0, h);
        for (let i = 0; i <= 48; i++) {
          const u = i / 48;
          const hill = Math.sin(u * 5.2 + li * 1.9 + t * spd) * 0.55
            + Math.cos(u * 11.4 + li * 3.1 - t * spd * 0.5) * 0.28
            + (li === 2 ? Math.sin(u * 42) * 0.14 : 0);
          const y = baseY - hill * amp + this.mySmooth * (3 + li * 2);
          ctx.lineTo(u * w, y);
        }
        ctx.lineTo(w, h);
        ctx.closePath();
        ctx.fillStyle = col;
        ctx.fill();
      });

      // Flowing emerald valley mist
      if (this.mistTex) {
        ctx.save();
        ctx.globalCompositeOperation = this.light ? 'soft-light' : 'screen';
        ctx.globalAlpha = this.light ? 0.36 : 0.24;
        const mw = Math.max(w, 640);
        const drift = (((t * 16) % mw) + mw) % mw;
        ctx.drawImage(this.mistTex, -drift, h * 0.72, mw, h * 0.18);
        ctx.drawImage(this.mistTex, mw - drift, h * 0.72, mw, h * 0.18);
        ctx.restore();
      }

      // Drifting forest fireflies / golden pollen + leaves
      ctx.save();
      if (!this.light) ctx.globalCompositeOperation = 'screen';
      for (const m of this.motes) {
        if (!this.staticMode) {
          m.x = ((m.x + m.vx * 1.3 * dt * this.speedCur) % 1 + 1) % 1;
          m.y = ((m.y + m.vy * 0.85 * dt * this.speedCur) % 1 + 1) % 1;
        }
        const mx = m.x * w + Math.sin(t * 0.9 + m.ph) * 14 + this.mxSmooth * 18 * m.depth;
        const my = m.y * h + this.mySmooth * 12 * m.depth;
        const tw = 0.25 + 0.75 * (0.5 + 0.5 * Math.sin(t * 1.9 + m.ph));
        ctx.fillStyle = this.light
          ? `rgba(176, 134, 42, ${(tw * 0.42).toFixed(3)})`
          : `rgba(148, 240, 178, ${(tw * 0.58 * this.brightCur).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(mx, my, m.r * (this.light ? 1.1 : 1.35), 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    _drawOceanScene(ctx, w, h, t, dt) {
      const bg = ctx.createLinearGradient(0, 0, 0, h);
      if (this.light) {
        bg.addColorStop(0, '#EDF7FA');
        bg.addColorStop(0.45, '#D7EDF5');
        bg.addColorStop(1, '#BBE0EC');
      } else {
        bg.addColorStop(0, '#020B16');
        bg.addColorStop(0.45, '#05192B');
        bg.addColorStop(0.82, '#072238');
        bg.addColorStop(1, '#020810');
      }
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, w, h);

      // Undulating oceanic caustic curtains
      ctx.save();
      ctx.globalCompositeOperation = this.light ? 'soft-light' : 'screen';
      for (let c = 0; c < 4; c++) {
        ctx.beginPath();
        const baseY = h * (0.22 + c * 0.14);
        ctx.moveTo(0, baseY);
        for (let i = 0; i <= 40; i++) {
          const u = i / 40;
          const y = baseY + Math.sin(u * 6.5 + t * (0.42 + c * 0.08) + c * 1.4) * (24 + c * 6) + this.mySmooth * 8;
          ctx.lineTo(u * w, y);
        }
        ctx.strokeStyle = this.light
          ? `rgba(14, 130, 165, ${(0.18 - c * 0.025).toFixed(3)})`
          : `rgba(104, 200, 232, ${(0.20 - c * 0.03).toFixed(3)})`;
        ctx.lineWidth = 22 - c * 3;
        ctx.stroke();
      }
      ctx.restore();

      // Deep ocean swells along the bottom
      const wavePalette = this.light
        ? ['rgba(94, 166, 192, 0.34)', 'rgba(56, 134, 164, 0.48)', 'rgba(26, 98, 128, 0.62)']
        : ['rgba(9, 44, 72, 0.62)', 'rgba(6, 30, 52, 0.82)', 'rgba(3, 15, 28, 0.96)'];
      wavePalette.forEach((col, wi) => {
        ctx.beginPath();
        const baseY = h * (0.74 + wi * 0.075);
        ctx.moveTo(0, h);
        for (let i = 0; i <= 50; i++) {
          const u = i / 50;
          const y = baseY + Math.sin(u * 7.5 + t * (0.55 + wi * 0.22) + wi * 2.1) * (16 - wi * 2) + this.mySmooth * (4 + wi * 2);
          ctx.lineTo(u * w, y);
        }
        ctx.lineTo(w, h);
        ctx.closePath();
        ctx.fillStyle = col;
        ctx.fill();
      });

      // Rising bioluminescent bubbles & shimmer motes
      ctx.save();
      if (!this.light) ctx.globalCompositeOperation = 'screen';
      for (const m of this.motes) {
        if (!this.staticMode) {
          m.x = ((m.x + Math.sin(t + m.ph) * 0.002 * dt * this.speedCur) % 1 + 1) % 1;
          m.y = ((m.y + m.vy * 1.15 * dt * this.speedCur) % 1 + 1) % 1;
        }
        const mx = m.x * w + this.mxSmooth * 18 * m.depth;
        const my = m.y * h + this.mySmooth * 12 * m.depth;
        const tw = 0.28 + 0.65 * (0.5 + 0.5 * Math.sin(t * 1.4 + m.ph));
        ctx.fillStyle = this.light
          ? `rgba(14, 110, 140, ${(tw * 0.34).toFixed(3)})`
          : `rgba(128, 226, 255, ${(tw * 0.50 * this.brightCur).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(mx, my, m.r * 1.15, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    _drawRoyalScene(ctx, w, h, t, dt) {
      const bg = ctx.createRadialGradient(w * 0.55, h * 0.32, 20, w * 0.5, h * 0.5, Math.max(w, h) * 0.92);
      if (this.light) {
        bg.addColorStop(0, '#FCF8EE');
        bg.addColorStop(0.55, '#F2E9D6');
        bg.addColorStop(1, '#E4D6BA');
      } else {
        bg.addColorStop(0, '#1D140A');
        bg.addColorStop(0.45, '#100B0A');
        bg.addColorStop(0.85, '#070608');
        bg.addColorStop(1, '#030304');
      }
      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, w, h);

      // Slow imperial silk gold ribbons sweeping smoothly across depth
      ctx.save();
      ctx.globalCompositeOperation = this.light ? 'multiply' : 'screen';
      for (let r = 0; r < 5; r++) {
        ctx.beginPath();
        const baseY = h * (0.24 + r * 0.14);
        ctx.moveTo(0, baseY);
        for (let i = 0; i <= 44; i++) {
          const u = i / 44;
          const y = baseY + Math.sin(u * 4.2 + t * (0.26 + r * 0.05) + r * 1.15) * (34 + r * 5) + this.mySmooth * (6 + r * 2);
          ctx.lineTo(u * w, y);
        }
        ctx.strokeStyle = this.light
          ? `rgba(168, 122, 42, ${(0.12 - r * 0.015).toFixed(3)})`
          : `rgba(223, 185, 110, ${(0.16 - r * 0.02).toFixed(3)})`;
        ctx.lineWidth = 1.6 + r * 0.4;
        ctx.stroke();
      }
      ctx.restore();

      if (this.terrainCache && !this.light) {
        const th = h * 0.24;
        ctx.save();
        ctx.globalAlpha = 0.72;
        ctx.drawImage(this.terrainCache, -14 + this.mxSmooth * 6, h - th + 4, w + 28, th);
        ctx.restore();
      }

      // Floating warm gold leaf particles
      ctx.save();
      if (!this.light) ctx.globalCompositeOperation = 'screen';
      for (const m of this.motes) {
        if (!this.staticMode) {
          m.x = ((m.x + m.vx * dt * this.speedCur) % 1 + 1) % 1;
          m.y = ((m.y + m.vy * 1.1 * dt * this.speedCur) % 1 + 1) % 1;
        }
        const mx = m.x * w + this.mxSmooth * 22 * m.depth;
        const my = m.y * h + this.mySmooth * 14 * m.depth;
        const tw = 0.25 + 0.75 * (0.5 + 0.5 * Math.sin(t * 1.5 + m.ph));
        ctx.fillStyle = this.light
          ? `rgba(148, 102, 26, ${(tw * 0.36).toFixed(3)})`
          : `rgba(255, 218, 142, ${(tw * 0.48 * this.brightCur).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(mx, my, m.r * 1.1, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    }

    drawFrame(dt) {
      const ctx = this.ctx;
      const w = this.w, h = this.h;
      const targetSpeed = this.state === 'thinking' ? 2.1 : (this.state === 'listening' ? 1.5 : (this.state === 'speaking' ? 1.65 : 1.0));
      const targetBright = this.state === 'thinking' ? 1.28 : (this.state === 'listening' ? 1.15 + this.voiceLevel * 0.5 : (this.state === 'speaking' ? 1.22 : 1.0));
      const ease = Math.min(1, dt * 3.5 || 1);
      this.speedCur += (targetSpeed - this.speedCur) * ease;
      this.brightCur += (targetBright - this.brightCur) * ease;
      this.mxSmooth += (this.mx - this.mxSmooth) * ease;
      this.mySmooth += (this.my - this.mySmooth) * ease;
      this.phase += dt * this.speedCur;
      const t = this.phase;

      ctx.clearRect(0, 0, w, h);

      const mode = this._normalizeBackdrop(this.backdrop);
      if (mode === 'nature') {
        this._drawNatureScene(ctx, w, h, t, dt);
        return;
      }
      if (mode === 'ocean') {
        this._drawOceanScene(ctx, w, h, t, dt);
        return;
      }
      if (mode === 'royal') {
        this._drawRoyalScene(ctx, w, h, t, dt);
        return;
      }

      if (this.light) {
        // Luminous Dawn Sky & Sunlit Mountain Horizon (Light Cosmic)
        const sky = ctx.createLinearGradient(0, 0, w * 0.35, h);
        sky.addColorStop(0, '#FBF9F4');
        sky.addColorStop(0.55, '#F0EAE0');
        sky.addColorStop(1, '#E2D8C7');
        ctx.fillStyle = sky;
        ctx.fillRect(0, 0, w, h);

        const lg = ctx.createRadialGradient(w * 0.72, h * 0.24, 16, w * 0.68, h * 0.30, Math.max(w, h) * 0.78);
        lg.addColorStop(0, 'rgba(223, 185, 110, 0.34)');
        lg.addColorStop(0.45, 'rgba(196, 152, 82, 0.12)');
        lg.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.fillStyle = lg;
        ctx.fillRect(0, 0, w, h);

        // Warm morning ridge silhouettes
        const ridges = ['rgba(186, 174, 154, 0.42)', 'rgba(154, 140, 118, 0.56)'];
        ridges.forEach((col, ri) => {
          ctx.beginPath();
          const baseY = h * (0.78 + ri * 0.08);
          ctx.moveTo(0, h);
          for (let i = 0; i <= 42; i++) {
            const u = i / 42;
            const y = baseY - (Math.sin(u * 4.8 + ri * 2.1) * 0.6 + Math.cos(u * 10.3 + ri) * 0.35) * (h * 0.065) + this.mySmooth * (3 + ri * 2);
            ctx.lineTo(u * w, y);
          }
          ctx.lineTo(w, h);
          ctx.closePath();
          ctx.fillStyle = col;
          ctx.fill();
        });

        for (const m of this.motes) {
          if (!this.staticMode) {
            m.x = ((m.x + m.vx * dt * this.speedCur) % 1 + 1) % 1;
            m.y = ((m.y + m.vy * dt * this.speedCur) % 1 + 1) % 1;
          }
          const mx = m.x * w + this.mxSmooth * 18 * m.depth;
          const my = m.y * h + this.mySmooth * 12 * m.depth;
          const tw = 0.25 + 0.65 * (0.5 + 0.5 * Math.sin(t * 1.2 + m.ph));
          ctx.fillStyle = `rgba(158, 115, 36, ${(tw * 0.28).toFixed(3)})`;
          ctx.beginPath();
          ctx.arc(mx, my, m.r, 0, Math.PI * 2);
          ctx.fill();
        }
        return;
      }

      // 1. Deep Atmospheric Cosmic Night Gradient
      const sky = ctx.createRadialGradient(w * 0.74, h * 0.30, 18, w * 0.45, h * 0.52, Math.max(w, h) * 0.95);
      sky.addColorStop(0, '#16110D');
      sky.addColorStop(0.28, '#0B0D14');
      sky.addColorStop(0.68, '#05070C');
      sky.addColorStop(1, '#020305');
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, w, h);

      // 2. Dual Parallax Drifting Cosmic Nebula Layers
      ctx.save();
      ctx.globalCompositeOperation = 'screen';
      ctx.globalAlpha = Math.min(0.95, 0.72 * this.brightCur);
      const nebShiftX = Math.sin(t * 0.14) * 28 + this.mxSmooth * 10;
      const nebShiftY = Math.cos(t * 0.11) * 18 + this.mySmooth * 7;
      ctx.drawImage(this.nebulaTex, -w * 0.08 + nebShiftX, -h * 0.06 + nebShiftY, w * 1.18, h * 1.12);

      // Subtle counter-drifting secondary stardust veil so sky motion feels visibly alive
      ctx.globalAlpha = Math.min(0.42, 0.28 * this.brightCur);
      const neb2X = -Math.cos(t * 0.09) * 32 + this.mxSmooth * 14;
      const neb2Y = Math.sin(t * 0.08) * 16 + this.mySmooth * 9;
      ctx.drawImage(this.nebulaTex, -w * 0.04 + neb2X, -h * 0.04 + neb2Y, w * 1.12, h * 1.08);
      ctx.restore();

      // 3. Drifting Multi-Magnitude Starfield + Hero Diffraction Flares + Shooting Stars
      for (const s of this.stars) {
        const px = ((s.x * w + t * 2.8 * s.depth + this.mxSmooth * 9 * s.depth) % w + w) % w;
        const py = s.y * h + this.mySmooth * 5 * s.depth;
        const tw = 0.40 + 0.60 * Math.sin(t * (s.twSpd * 1.8) + s.tw);
        const alpha = Math.min(0.98, s.baseA * (0.45 + 0.55 * tw) * this.brightCur);
        ctx.fillStyle = `rgba(${s.col}, ${alpha.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(px, py, s.r, 0, Math.PI * 2);
        ctx.fill();

        if (s.flare) {
          const fl = s.r * (4.4 + tw * 2.4);
          ctx.strokeStyle = `rgba(${s.col}, ${(alpha * 0.45).toFixed(3)})`;
          ctx.lineWidth = 0.68;
          ctx.beginPath();
          ctx.moveTo(px - fl, py); ctx.lineTo(px + fl, py);
          ctx.moveTo(px, py - fl); ctx.lineTo(px, py + fl);
          ctx.stroke();
        }
      }

      // Periodic golden-ivory shooting star streaks across the upper sky
      if (!this.staticMode && dt > 0) {
        if (t >= this.nextMeteorAt && this.meteors.length < 2) {
          const seed = hash2(Math.floor(t * 10), this.meteors.length + 3);
          this.meteors.push({
            x: 0.25 + seed * 0.65,
            y: 0.06 + hash2(seed * 9, 2.1) * 0.34,
            vx: -0.34 - seed * 0.14,
            vy: 0.14 + seed * 0.08,
            life: 0,
            maxLife: 0.85 + seed * 0.35,
          });
          this.nextMeteorAt = t + 3.4 + seed * 2.8;
        }
        ctx.save();
        ctx.globalCompositeOperation = 'screen';
        for (let i = this.meteors.length - 1; i >= 0; i--) {
          const mt = this.meteors[i];
          mt.x += mt.vx * dt;
          mt.y += mt.vy * dt;
          mt.life += dt;
          if (mt.life >= mt.maxLife) { this.meteors.splice(i, 1); continue; }
          const env = Math.sin((mt.life / mt.maxLife) * Math.PI);
          const x1 = mt.x * w, y1 = mt.y * h;
          const x0 = x1 - mt.vx * 190, y0 = y1 - mt.vy * 190;
          const mg = ctx.createLinearGradient(x0, y0, x1, y1);
          mg.addColorStop(0, 'rgba(255, 224, 158, 0)');
          mg.addColorStop(0.75, `rgba(255, 232, 180, ${(0.45 * env).toFixed(3)})`);
          mg.addColorStop(1, `rgba(255, 252, 238, ${(0.95 * env).toFixed(3)})`);
          ctx.strokeStyle = mg;
          ctx.lineWidth = 1.6;
          ctx.beginPath();
          ctx.moveTo(x0, y0);
          ctx.lineTo(x1, y1);
          ctx.stroke();
        }
        ctx.restore();
      }

      // 4. Slowly Rotating Tilted Spiral Galaxy (Open Upper-Right Deep Space)
      if (this.galaxyTex) {
        const gx = w * 0.85 + this.mxSmooth * 10;
        const gy = h * 0.21 + this.mySmooth * 7;
        const gSize = Math.min(w, h) * 0.44;
        ctx.save();
        ctx.translate(gx, gy);
        ctx.rotate(-0.28);
        ctx.scale(1, 0.56);
        ctx.rotate(t * 0.055);
        ctx.globalCompositeOperation = 'screen';
        ctx.globalAlpha = Math.min(0.94, (0.72 + 0.08 * Math.sin(t * 0.6)) * this.brightCur);
        ctx.drawImage(this.galaxyTex, -gSize * 0.5, -gSize * 0.5, gSize, gSize);
        ctx.restore();
      }

      // 5. Smooth Obsidian Mountain Horizon Silhouettes + Dual-Layer Flowing Valley Mist
      const th = h * 0.26;
      if (this.terrainCache) {
        ctx.drawImage(this.terrainCache, -14 + this.mxSmooth * 6, h - th + 4, w + 28, th);
      }

      if (this.mistTex) {
        ctx.save();
        ctx.globalCompositeOperation = 'screen';
        ctx.globalAlpha = Math.min(0.54, 0.34 * this.brightCur);
        const mw = Math.max(w, 640);
        const drift = (((t * 14) % mw) + mw) % mw;
        const mistY = h - th * 0.94;
        const mistH = th * 0.58;
        ctx.drawImage(this.mistTex, -drift, mistY, mw, mistH);
        ctx.drawImage(this.mistTex, mw - drift, mistY, mw, mistH);
        ctx.restore();
      }

      // 7. Ambient Slow Golden Dust Motes
      ctx.save();
      ctx.globalCompositeOperation = 'screen';
      for (const m of this.motes) {
        if (!this.staticMode) {
          m.x = ((m.x + m.vx * dt * this.speedCur) % 1 + 1) % 1;
          m.y = ((m.y + m.vy * dt * this.speedCur) % 1 + 1) % 1;
        }
        const mx = m.x * w + this.mxSmooth * 20 * m.depth;
        const my = m.y * h + this.mySmooth * 14 * m.depth;
        const tw = 0.2 + 0.7 * (0.5 + 0.5 * Math.sin(t * 1.2 + m.ph));
        ctx.fillStyle = `rgba(246, 213, 142, ${(tw * 0.36 * this.brightCur).toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(mx, my, m.r, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();

      if (!this.privacy && Math.abs(this.marketPct) >= 0.4) {
        const strength = Math.min(0.08, Math.abs(this.marketPct) * 0.012);
        const c = this.marketPct > 0 ? '63,182,139' : '239,91,91';
        const eg = ctx.createLinearGradient(0, 0, w, 0);
        eg.addColorStop(0, `rgba(${c},${strength})`);
        eg.addColorStop(0.16, `rgba(${c},0)`);
        eg.addColorStop(0.84, `rgba(${c},0)`);
        eg.addColorStop(1, `rgba(${c},${strength})`);
        ctx.fillStyle = eg;
        ctx.fillRect(0, 0, w, h);
      }

      const now = performance.now();
      if (now < this.errorUntil) {
        const rem = (this.errorUntil - now) / 2000;
        const eg = ctx.createRadialGradient(w / 2, h / 2, w * 0.25, w / 2, h / 2, w * 0.72);
        eg.addColorStop(0, 'rgba(239,91,91,0)');
        eg.addColorStop(1, `rgba(239,91,91,${(0.24 * rem).toFixed(3)})`);
        ctx.fillStyle = eg;
        ctx.fillRect(0, 0, w, h);
      }
    }
  }

  // ---------------- Golden Particles Wordmark Splash Screen ----------------
  function playTitleSplash(appName, lowMotion, onDone) {
    if (window.RoyaltyTitleCard && typeof window.RoyaltyTitleCard.play === 'function') {
      window.RoyaltyTitleCard.play(appName, lowMotion, onDone);
      return;
    }
    const overlay = document.getElementById('startupOverlay');
    if (overlay) overlay.style.display = 'none';
    onDone && onDone();
  }

  // ---------------- Circular Telemetry Rings (CPU, RAM, Battery) ----------------
  function renderSystemRings(lp) {
    const cpu = lp?.cpu_pct != null ? Math.round(lp.cpu_pct) : null;
    const ram = lp?.ram_pct != null ? Math.round(lp.ram_pct) : null;
    const bat = lp?.battery_pct != null ? Math.round(lp.battery_pct) : null;

    const ring = (pct, label, iconSvg, sub) => {
      const val = pct == null ? 0 : Math.max(0, Math.min(100, pct));
      const r = 21, c = 2 * Math.PI * r;
      const off = c - (val / 100) * c;
      return `<div class="sys-ring-item">
        <div class="sys-ring-svg-wrap">
          <svg viewBox="0 0 54 54" class="sys-ring-svg">
            <circle cx="27" cy="27" r="${r}" fill="none" stroke="rgba(223,185,110,0.14)" stroke-width="3.2"/>
            <circle cx="27" cy="27" r="${r}" fill="none" stroke="var(--accent)" stroke-width="3.2"
              stroke-linecap="round" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${off.toFixed(1)}"
              transform="rotate(-90 27 27)"/>
          </svg>
          <div class="sys-ring-icon">${iconSvg}</div>
        </div>
        <div class="sys-ring-val mono">${pct == null ? (sub || 'AC') : val + '%'}</div>
        <div class="sys-ring-lbl">${label}</div>
      </div>`;
    };

    const cpuIco = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9" y="9" width="6" height="6"/><line x1="9" y1="2" x2="9" y2="6"/><line x1="15" y1="2" x2="15" y2="6"/><line x1="9" y1="18" x2="9" y2="22"/><line x1="15" y1="18" x2="15" y2="22"/><line x1="2" y1="9" x2="6" y2="9"/><line x1="2" y1="15" x2="6" y2="15"/><line x1="18" y1="9" x2="22" y2="9"/><line x1="18" y1="15" x2="22" y2="15"/></svg>';
    const ramIco = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><ellipse cx="12" cy="6" rx="8" ry="3"/><path d="M4 6v6c0 1.66 3.58 3 8 3s8-1.34 8-3V6"/><path d="M4 12v6c0 1.66 3.58 3 8 3s8-1.34 8-3v-6"/></svg>';
    const batIco = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="6" y="4" width="12" height="18" rx="2"/><line x1="10" y1="1" x2="14" y2="1"/><path d="M10 11h4v5h-4z" fill="currentColor" opacity="0.45"/></svg>';

    return `<div class="sys-rings-row">
      ${ring(cpu, 'CPU', cpuIco)}
      ${ring(ram, 'Memory', ramIco)}
      ${ring(bat, lp?.power_plugged ? 'Charging' : 'Battery', batIco, 'AC')}
    </div>`;
  }

  function renderBitcoinMedallion() {
    return `<div class="btc-medallion" aria-hidden="true">
      <svg viewBox="0 0 64 64" width="54" height="54">
        <defs>
          <radialGradient id="btcAura" cx="50%" cy="50%" r="50%">
            <stop offset="0%" stop-color="rgba(255,232,168,0.42)"/>
            <stop offset="65%" stop-color="rgba(223,185,110,0.12)"/>
            <stop offset="100%" stop-color="rgba(0,0,0,0)"/>
          </radialGradient>
          <linearGradient id="btcRim" x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stop-color="#FFF2CC"/>
            <stop offset="50%" stop-color="#DFB96E"/>
            <stop offset="100%" stop-color="#8C6220"/>
          </linearGradient>
        </defs>
        <circle cx="32" cy="32" r="30" fill="url(#btcAura)"/>
        <circle cx="32" cy="32" r="22" fill="rgba(18,15,10,0.88)" stroke="url(#btcRim)" stroke-width="1.6"/>
        <circle cx="32" cy="32" r="18.5" fill="none" stroke="rgba(255,242,204,0.28)" stroke-width="0.7"/>
        <text x="32" y="39" text-anchor="middle" fill="#FFF2CC" font-size="22" font-weight="700" font-family="Cinzel, Georgia, serif">₿</text>
      </svg>
    </div>`;
  }

  function renderBrainRing(readyCount, totalCount) {
    const ratio = totalCount ? Math.max(0.25, readyCount / totalCount) : 0.75;
    const r = 27, c = 2 * Math.PI * r;
    const goldArc = c * 0.42;
    const greenArc = c * (ratio * 0.42);
    return `<div class="brain-ring-wrap">
      <svg viewBox="0 0 68 68" width="66" height="66" class="brain-ring-svg">
        <circle cx="34" cy="34" r="${r}" fill="none" stroke="rgba(255,255,255,0.06)" stroke-width="2.6"/>
        <circle cx="34" cy="34" r="${r}" fill="none" stroke="#DFB96E" stroke-width="2.8" stroke-linecap="round"
          stroke-dasharray="${goldArc.toFixed(1)} ${(c - goldArc).toFixed(1)}" transform="rotate(-115 34 34)"/>
        <circle cx="34" cy="34" r="${r}" fill="none" stroke="var(--success)" stroke-width="2.6" stroke-linecap="round"
          stroke-dasharray="${greenArc.toFixed(1)} ${(c - greenArc).toFixed(1)}" transform="rotate(65 34 34)"/>
      </svg>
      <div class="brain-ring-inner">
        <svg width="32" height="32" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
          <path d="M9.5 2A2.5 2.5 0 0 1 12 4.5v15a2.5 2.5 0 0 1-4.96.44A2.5 2.5 0 0 1 4 17.5a2.5 2.5 0 0 1-1.35-4.38A2.5 2.5 0 0 1 4.5 9 2.5 2.5 0 0 1 7 4.5 2.5 2.5 0 0 1 9.5 2z"/>
          <path d="M14.5 2A2.5 2.5 0 0 0 12 4.5v15a2.5 2.5 0 0 0 4.96.44A2.5 2.5 0 0 0 20 17.5a2.5 2.5 0 0 0 1.35-4.38A2.5 2.5 0 0 0 19.5 9 2.5 2.5 0 0 0 17 4.5 2.5 2.5 0 0 0 14.5 2z"/>
          <circle cx="8" cy="9" r="0.8" fill="currentColor"/><circle cx="16" cy="9" r="0.8" fill="currentColor"/>
          <circle cx="8" cy="14" r="0.8" fill="currentColor"/><circle cx="16" cy="14" r="0.8" fill="currentColor"/>
        </svg>
      </div>
    </div>`;
  }

  // ---------------- Interactive Knowledge Constellation Graph (Image 1 Aesthetic) ----------------
  function renderKnowledgeGraph(memory, contacts) {
    const W = 720, H = 320, cx = W / 2, cy = H / 2;
    const prof = memory?.profile || {};
    const projs = (prof.projects || []).slice(0, 3);
    const skills = (prof.skills || []).slice(0, 3);
    const tasks = (memory?.tasks || []).filter(t => !t.done).slice(0, 2);
    const wl = (memory?.watchlist || []).slice(0, 2);
    const waCnt = (contacts || []).length;

    const rawNodes = [
      ...projs.map(p => ({ label: p.split(/[:\u2014\u2013]| - /)[0].trim().slice(0, 18), tag: 'Project', tab: 'profile' })),
      ...skills.map(s => ({ label: s.slice(0, 18), tag: 'Skill', tab: 'profile' })),
      ...tasks.map(t => ({ label: t.title.slice(0, 18), tag: 'Task', tab: 'tasks' })),
      ...wl.map(w => ({ label: `${w.symbol} Watch`, tag: 'Market', tab: 'watchlist' })),
      { label: `${waCnt} Contacts`, tag: 'WhatsApp', tab: 'contacts' },
    ];
    if (!rawNodes.length) {
      rawNodes.push(
        { label: 'MentorAI', tag: 'Project', tab: 'profile' },
        { label: 'PromptOps', tag: 'Project', tab: 'profile' },
        { label: 'Daily Tasks', tag: 'Tasks', tab: 'tasks' },
        { label: 'BTCINR Pulse', tag: 'Market', tab: 'watchlist' },
        { label: 'WhatsApp Hub', tag: 'Contacts', tab: 'contacts' },
        { label: 'Local Privacy', tag: 'Vault', tab: 'personal' }
      );
    }

    const list = rawNodes.slice(0, 8);
    let edges = '', orbs = '';
    list.forEach((n, i) => {
      const ang = (i / list.length) * Math.PI * 2 - Math.PI / 2;
      const radX = i % 2 === 0 ? 235 : 175;
      const radY = i % 2 === 0 ? 112 : 92;
      const x = cx + Math.cos(ang) * radX;
      const y = cy + Math.sin(ang) * radY;
      edges += `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="rgba(223,185,110,0.34)" stroke-width="1.2"/>`;
      if (i > 0) {
        const prevAng = ((i - 1) / list.length) * Math.PI * 2 - Math.PI / 2;
        const px = cx + Math.cos(prevAng) * ((i - 1) % 2 === 0 ? 235 : 175);
        const py = cy + Math.sin(prevAng) * ((i - 1) % 2 === 0 ? 112 : 92);
        edges += `<line x1="${px.toFixed(1)}" y1="${py.toFixed(1)}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="rgba(223,185,110,0.12)" stroke-width="1" stroke-dasharray="3 4"/>`;
      }
      orbs += `<g class="kg-node" transform="translate(${x.toFixed(1)},${y.toFixed(1)})" style="cursor:pointer;" onclick="switchView('memory'); activeMemTab='${n.tab}'; renderMemoryView()">
        <circle r="16" fill="rgba(223,185,110,0.08)" stroke="rgba(223,185,110,0.38)" stroke-width="1"/>
        <circle r="5" fill="#DFB96E"/>
        <text x="0" y="29" text-anchor="middle" fill="#ECEEF2" font-size="11.5" font-weight="600" font-family="Lora, Georgia, serif">${n.label}</text>
        <text x="0" y="-21" text-anchor="middle" fill="#DFB96E" font-size="9.5" letter-spacing="0.08em" font-family="JetBrains Mono, monospace">${n.tag.toUpperCase()}</text>
      </g>`;
    });

    const centerLabel = (prof.name || 'Tarun').split(' ')[0];
    const centerOrb = `<g transform="translate(${cx},${cy})">
      <circle r="44" fill="rgba(223,185,110,0.09)" stroke="rgba(223,185,110,0.42)" stroke-width="1.4"/>
      <circle r="28" fill="rgba(223,185,110,0.18)" stroke="#DFB96E" stroke-width="1.8"/>
      <path d="M0 -11 L2.8 -2.8 L11 0 L2.8 2.8 L0 11 L-2.8 2.8 L-11 0 L-2.8 -2.8 Z" fill="#FFF2CC"/>
      <text x="0" y="61" text-anchor="middle" fill="#F6D58E" font-size="12" font-weight="700" letter-spacing="0.14em" font-family="Cinzel, Georgia, serif">${centerLabel.toUpperCase()} OS</text>
    </g>`;

    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%; max-height:310px; overflow:visible;">
      <defs>
        <radialGradient id="kgGlow" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stop-color="rgba(223,185,110,0.22)"/>
          <stop offset="100%" stop-color="rgba(0,0,0,0)"/>
        </radialGradient>
      </defs>
      <circle cx="${cx}" cy="${cy}" r="145" fill="url(#kgGlow)"/>
      ${edges}${centerOrb}${orbs}
    </svg>`;
  }

  // ---------------- M1 Sparkline, M2 Candles, M3 RSI Gauge ----------------
  function renderSparkline(candles, chgPct, privacy) {
    if (!candles || candles.length < 2) return '';
    const vals = candles.map(c => c.c);
    const min = Math.min(...vals), max = Math.max(...vals);
    const span = Math.max(1e-6, max - min);
    const W = 240, H = 56, pad = 6;
    const pts = vals.map((v, i) => {
      const x = pad + (i / (vals.length - 1)) * (W - pad * 2);
      const y = H - pad - ((v - min) / span) * (H - pad * 2);
      return [x, y];
    });
    const d = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
    const area = `${d} L${pts[pts.length - 1][0].toFixed(1)},${H} L${pts[0][0].toFixed(1)},${H} Z`;
    const color = (chgPct || 0) >= 0 ? '#DFB96E' : 'var(--danger)';
    const last = pts[pts.length - 1];
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%; height:56px; overflow:visible;">
      <path d="${area}" fill="${color}" opacity="0.16"></path>
      <path d="${d}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round"></path>
      <circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="3.6" fill="#FFF2CC" stroke="${color}" stroke-width="1.5" class="${privacy ? 'privacy-sensitive' : ''}"></circle>
    </svg>`;
  }

  function renderCandlesticks(candles) {
    if (!candles || !candles.length) return '';
    const slice = candles.slice(-16);
    const lows = slice.map(c => c.l), highs = slice.map(c => c.h);
    const min = Math.min(...lows), max = Math.max(...highs);
    const span = Math.max(1e-6, max - min);
    const W = 260, H = 74, pad = 6;
    const step = (W - pad * 2) / slice.length;
    const mapY = v => H - pad - ((v - min) / span) * (H - pad * 2);

    const shapes = slice.map((c, i) => {
      const cx = pad + i * step + step * 0.5;
      const up = c.c >= c.o;
      const col = up ? 'var(--success)' : 'var(--danger)';
      const yH = mapY(c.h), yL = mapY(c.l), yO = mapY(c.o), yC = mapY(c.c);
      const top = Math.min(yO, yC), bh = Math.max(2, Math.abs(yC - yO));
      const bw = Math.max(3, step * 0.55);
      return `<line x1="${cx.toFixed(1)}" y1="${yH.toFixed(1)}" x2="${cx.toFixed(1)}" y2="${yL.toFixed(1)}" stroke="${col}" stroke-width="1.2"/>
              <rect x="${(cx - bw / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="1" fill="${col}"/>`;
    }).join('');
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%; height:74px;">${shapes}</svg>`;
  }

  function renderRSIGauge(rsi, privacy) {
    if (rsi == null) return '';
    const val = Math.max(0, Math.min(100, Number(rsi)));
    const ang = -90 + (val / 100) * 180;
    const label = val > 70 ? 'Overbought' : (val < 30 ? 'Oversold' : 'Neutral');
    return `<div style="display:flex; align-items:center; gap:10px;">
      <svg viewBox="0 0 120 68" style="width:110px; height:62px; flex-shrink:0;">
        <path d="M12,60 A48,48 0 0,1 38,17" fill="none" stroke="var(--success)" stroke-width="8" stroke-linecap="round"/>
        <path d="M40,16 A48,48 0 0,1 80,16" fill="none" stroke="var(--border)" stroke-width="8"/>
        <path d="M82,17 A48,48 0 0,1 108,60" fill="none" stroke="var(--danger)" stroke-width="8" stroke-linecap="round"/>
        <g transform="translate(60,60) rotate(${ang.toFixed(1)})">
          <line x1="0" y1="0" x2="0" y2="-40" stroke="var(--text)" stroke-width="2.2" stroke-linecap="round"/>
          <circle cx="0" cy="0" r="4" fill="var(--accent)"/>
        </g>
      </svg>
      <div>
        <div class="mono ${privacy ? 'privacy-sensitive' : ''}" style="font-weight:700; font-size:15px;">RSI ${val.toFixed(1)}</div>
        <div style="font-size:12px; color:var(--muted);">${label}</div>
      </div>
    </div>`;
  }

  // ---------------- B1 Brain Network SVG ----------------
  function renderBrainNetwork(providers) {
    const W = 560, H = 260, cx = W / 2, cy = H / 2;
    const list = (providers || []).slice(0, 14);
    const n = Math.max(1, list.length);
    const rx = 215, ry = 98;
    let lines = '', nodes = '';
    list.forEach((p, i) => {
      const a = (i / n) * Math.PI * 2 - Math.PI / 2;
      const x = cx + Math.cos(a) * rx;
      const y = cy + Math.sin(a) * ry;
      const ready = p.status === 'ready';
      const cool = p.status.startsWith('cooling');
      const col = ready ? 'var(--success)' : (cool ? 'var(--warning)' : 'var(--border)');
      const dash = cool ? 'stroke-dasharray="4 4"' : '';
      const op = p.key_present ? (ready ? 0.85 : 0.7) : 0.25;
      lines += `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="${col}" stroke-width="${ready ? 1.8 : 1.1}" ${dash} opacity="${op}"/>`;
      nodes += `<g transform="translate(${x.toFixed(1)},${y.toFixed(1)})" opacity="${p.key_present ? 1 : 0.45}">
        <rect x="-44" y="-14" width="88" height="28" rx="14" fill="var(--surface)" stroke="${col}" stroke-width="1.3"/>
        <circle cx="-31" cy="0" r="3.5" fill="${col}"/>
        <text x="6" y="4" text-anchor="middle" fill="var(--text)" font-size="10.5" font-family="Lora, Georgia, serif" font-weight="600">${p.name.slice(0, 11)}</text>
      </g>`;
    });
    const hub = `<g transform="translate(${cx},${cy})">
      <circle r="34" fill="var(--accent-soft)" stroke="var(--accent)" stroke-width="1.8"/>
      <text x="0" y="4" text-anchor="middle" fill="var(--text)" font-size="12" font-weight="700" font-family="Cinzel, Georgia, serif">Router</text>
    </g>`;
    return `<svg viewBox="0 0 ${W} ${H}" style="width:100%; max-height:250px;">${lines}${hub}${nodes}</svg>`;
  }

  return {
    AuroraEngine,
    playTitleSplash,
    renderSystemRings,
    renderBitcoinMedallion,
    renderBrainRing,
    renderKnowledgeGraph,
    renderSparkline,
    renderCandlesticks,
    renderRSIGauge,
    renderBrainNetwork,
  };
})();
