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
      this.sceneCaches = {};
      this.glowSprites = {
        gold: this._makeGlowSprite('255,222,148'),
        emerald: this._makeGlowSprite('148,242,182'),
        aqua: this._makeGlowSprite('128,228,255'),
        warm: this._makeGlowSprite('176,128,44'),
        teal: this._makeGlowSprite('14,122,158'),
      };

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
      this.sceneCaches = {};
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

    _makeGlowSprite(rgb) {
      const s = 32;
      const c = document.createElement('canvas');
      c.width = s; c.height = s;
      const ctx = c.getContext('2d');
      const g = ctx.createRadialGradient(s / 2, s / 2, 0, s / 2, s / 2, s / 2);
      g.addColorStop(0, `rgba(${rgb}, 1)`);
      g.addColorStop(0.24, `rgba(${rgb}, 0.55)`);
      g.addColorStop(0.65, `rgba(${rgb}, 0.14)`);
      g.addColorStop(1, `rgba(${rgb}, 0)`);
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, s, s);
      return c;
    }

    _getSceneTex(name) {
      const key = `${name}_${this.light ? 'L' : 'D'}_${Math.min(1920, this.w)}`;
      if (this.sceneCaches[key]) return this.sceneCaches[key];
      let tex = null;
      if (name === 'nature') tex = this._buildNatureSceneCache(this.light);
      else if (name === 'ocean') tex = this._buildOceanSceneCache(this.light);
      else if (name === 'royal') tex = this._buildRoyalSceneCache(this.light);
      else if (name === 'cosmic_light') tex = this._buildCosmicLightCache();
      if (tex) this.sceneCaches[key] = tex;
      return tex;
    }

    _drawPineTreeRow(ctx, W, H, baseY, amp, seed, count, minH, maxH, fillCol) {
      // Crisp individual layered conifer silhouettes across mountain ridgelines
      ctx.fillStyle = fillCol;
      for (let i = 0; i < count; i++) {
        const u = (i + hash2(i, seed) * 0.6) / count;
        const x = u * W;
        const roll = fbm(u * 3.8 + seed, seed * 0.6, 4);
        const peak = 1 - Math.abs(fbm(u * 7.6 + seed * 1.4, 1.3, 3) * 2 - 1);
        const groundY = H * (baseY - (roll * 0.6 + peak * 0.4 - 0.35) * amp);
        const th = H * (minH + hash2(i * 2.7, seed) * (maxH - minH));
        const tw = th * (0.28 + hash2(i * 4.1, seed) * 0.14);
        const topY = groundY - th;
        ctx.beginPath();
        ctx.moveTo(x, topY);
        ctx.lineTo(x + tw * 0.42, topY + th * 0.36);
        ctx.lineTo(x + tw * 0.22, topY + th * 0.36);
        ctx.lineTo(x + tw * 0.72, topY + th * 0.70);
        ctx.lineTo(x + tw * 0.44, topY + th * 0.70);
        ctx.lineTo(x + tw, groundY + 6);
        ctx.lineTo(x - tw, groundY + 6);
        ctx.lineTo(x - tw * 0.44, topY + th * 0.70);
        ctx.lineTo(x - tw * 0.72, topY + th * 0.70);
        ctx.lineTo(x - tw * 0.22, topY + th * 0.36);
        ctx.lineTo(x - tw * 0.42, topY + th * 0.36);
        ctx.closePath();
        ctx.fill();
      }
    }

    _buildNatureSceneCache(isLight) {
      // Soft atmospheric sky + volumetric forest light beams in smooth lower res, composited onto crisp native canvas!
      const sW = 720, sH = 420;
      const skyC = document.createElement('canvas');
      skyC.width = sW; skyC.height = sH;
      const sctx = skyC.getContext('2d');
      const img = sctx.createImageData(sW, sH);
      const d = img.data;
      for (let y = 0; y < sH; y++) {
        const ny = y / sH;
        for (let x = 0; x < sW; x++) {
          const nx = x / sW;
          const sunSpot = Math.exp(-((nx - 0.70) ** 2 * 4.2 + (ny - 0.16) ** 2 * 6.8));
          const warp = fbm(nx * 3.4 + 1.2, ny * 3.1 + 0.8, 3);
          const cloud = fbm(nx * 5.2 + warp * 1.1, ny * 4.4 - warp * 0.8, 4);
          const fog = Math.exp(-((ny - 0.62) ** 2) * 16.0) * (0.4 + 0.6 * cloud);
          let r, g, b;
          if (isLight) {
            r = 228 - ny * 38 + sunSpot * 26 + fog * 16 + cloud * 10;
            g = 240 - ny * 24 + sunSpot * 22 + fog * 18 + cloud * 10;
            b = 226 - ny * 34 + sunSpot * 8 + fog * 14 + cloud * 8;
          } else {
            const lift = sunSpot * 0.55 + cloud * 0.25;
            r = 4 + lift * 22 + fog * 22;
            g = 15 + lift * 58 + fog * 46;
            b = 11 + lift * 38 + fog * 32;
          }
          const idx = (y * sW + x) * 4;
          d[idx] = Math.max(0, Math.min(255, r));
          d[idx + 1] = Math.max(0, Math.min(255, g));
          d[idx + 2] = Math.max(0, Math.min(255, b));
          d[idx + 3] = 255;
        }
      }
      sctx.putImageData(img, 0, 0);

      // Render razor-sharp multi-plane ridges & conifers at native viewport resolution
      const W = Math.min(1920, Math.max(960, Math.floor(this.w)));
      const H = Math.min(1080, Math.max(540, Math.floor(this.h)));
      const c = document.createElement('canvas');
      c.width = W; c.height = H;
      const ctx = c.getContext('2d');
      ctx.drawImage(skyC, 0, 0, W, H);

      const layers = isLight
        ? [
            { seed: 3.1, baseY: 0.56, amp: 0.16, trees: 0, fill0: 'rgba(132,164,140,0.72)', fill1: 'rgba(188,210,192,0.92)', rim: 'rgba(255,244,210,0.55)' },
            { seed: 7.9, baseY: 0.68, amp: 0.14, trees: 75, tCol: '#416B4F', tMin: 0.02, tMax: 0.048, fill0: 'rgba(72,114,84,0.88)', fill1: 'rgba(104,146,114,0.96)', rim: 'rgba(235,242,204,0.34)' },
            { seed: 13.7, baseY: 0.79, amp: 0.11, trees: 65, tCol: '#20422D', tMin: 0.032, tMax: 0.072, fill0: 'rgba(32,66,45,0.96)', fill1: 'rgba(46,84,58,0.98)', rim: 'rgba(190,226,192,0.24)' },
            { seed: 19.4, baseY: 0.90, amp: 0.07, trees: 46, tCol: '#0D2116', tMin: 0.045, tMax: 0.10, fill0: 'rgba(13,33,22,0.99)', fill1: 'rgba(8,20,14,1)', rim: 'rgba(124,212,160,0.18)' },
          ]
        : [
            { seed: 3.1, baseY: 0.56, amp: 0.16, trees: 0, fill0: 'rgba(15,44,30,0.78)', fill1: 'rgba(7,24,17,0.94)', rim: 'rgba(148,228,184,0.22)' },
            { seed: 7.9, baseY: 0.68, amp: 0.14, trees: 75, tCol: '#0B2418', tMin: 0.02, tMax: 0.048, fill0: 'rgba(10,34,23,0.92)', fill1: 'rgba(5,19,13,0.97)', rim: 'rgba(136,216,170,0.20)' },
            { seed: 13.7, baseY: 0.79, amp: 0.11, trees: 65, tCol: '#06160E', tMin: 0.032, tMax: 0.072, fill0: 'rgba(6,22,15,0.97)', fill1: 'rgba(3,12,8,0.99)', rim: 'rgba(124,212,160,0.22)' },
            { seed: 19.4, baseY: 0.90, amp: 0.07, trees: 46, tCol: '#020906', tMin: 0.045, tMax: 0.10, fill0: 'rgba(2,10,7,0.99)', fill1: 'rgba(1,5,3,1)', rim: 'rgba(124,212,160,0.14)' },
          ];

      layers.forEach(L => {
        const pts = [];
        for (let i = 0; i <= 320; i++) {
          const u = i / 320;
          const rNoise = fbm(u * 3.8 + L.seed, L.seed * 0.6, 4);
          const peak = 1 - Math.abs(fbm(u * 7.6 + L.seed * 1.4, 1.3, 3) * 2 - 1);
          pts.push([u * W, Math.max(20, Math.min(H - 2, H * (L.baseY - (rNoise * 0.6 + peak * 0.4 - 0.35) * L.amp)))]);
        }
        ctx.beginPath();
        ctx.moveTo(0, H);
        pts.forEach(([px, py]) => ctx.lineTo(px, py));
        ctx.lineTo(W, H);
        ctx.closePath();
        const lg = ctx.createLinearGradient(0, H * (L.baseY - L.amp), 0, H);
        lg.addColorStop(0, L.fill0);
        lg.addColorStop(1, L.fill1);
        ctx.fillStyle = lg;
        ctx.fill();

        if (L.trees) {
          this._drawPineTreeRow(ctx, W, H, L.baseY, L.amp, L.seed, L.trees, L.tMin, L.tMax, L.tCol);
        }

        ctx.beginPath();
        pts.forEach(([px, py], idx) => (idx === 0 ? ctx.moveTo(px, py) : ctx.lineTo(px, py)));
        ctx.strokeStyle = L.rim;
        ctx.lineWidth = 1.1;
        ctx.stroke();

        const mg = ctx.createLinearGradient(0, H * (L.baseY - 0.01), 0, H * (L.baseY + 0.14));
        mg.addColorStop(0, 'rgba(0,0,0,0)');
        mg.addColorStop(0.5, isLight ? 'rgba(232,244,234,0.34)' : 'rgba(54,112,84,0.16)');
        mg.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.fillStyle = mg;
        ctx.fillRect(0, H * (L.baseY - 0.01), W, H * 0.15);
      });
      return c;
    }

    _buildOceanSceneCache(isLight) {
      const sW = 720, sH = 420;
      const skyC = document.createElement('canvas');
      skyC.width = sW; skyC.height = sH;
      const sctx = skyC.getContext('2d');
      const img = sctx.createImageData(sW, sH);
      const d = img.data;
      for (let y = 0; y < sH; y++) {
        const ny = y / sH;
        for (let x = 0; x < sW; x++) {
          const nx = x / sW;
          const surfGlow = Math.exp(-((nx - 0.56) ** 2 * 3.4 + (ny - 0.04) ** 2 * 4.8));
          const warp = fbm(nx * 4.2 + 0.9, ny * 3.8 + 1.7, 3);
          const f1 = fbm(nx * 8.4 + warp * 1.4, ny * 6.5 + 0.4, 4);
          const f2 = fbm(nx * 8.4 - warp * 1.1 + 3.7, ny * 6.5 + 2.1, 4);
          const caustic = Math.pow(Math.max(0, 1 - Math.abs(f1 - f2) * 5.2), 2.4) * Math.max(0.08, 1 - ny * 1.15);
          let r, g, b;
          if (isLight) {
            r = 224 - ny * 98 + surfGlow * 34 + caustic * 64;
            g = 244 - ny * 64 + surfGlow * 24 + caustic * 80;
            b = 250 - ny * 38 + surfGlow * 14 + caustic * 68;
          } else {
            r = 3 + ny * 2 + surfGlow * 26 + caustic * 46;
            g = 25 - ny * 16 + surfGlow * 78 + caustic * 128;
            b = 48 - ny * 26 + surfGlow * 116 + caustic * 162;
          }
          const idx = (y * sW + x) * 4;
          d[idx] = Math.max(0, Math.min(255, r));
          d[idx + 1] = Math.max(0, Math.min(255, g));
          d[idx + 2] = Math.max(0, Math.min(255, b));
          d[idx + 3] = 255;
        }
      }
      sctx.putImageData(img, 0, 0);

      const W = Math.min(1920, Math.max(960, Math.floor(this.w)));
      const H = Math.min(1080, Math.max(540, Math.floor(this.h)));
      const c = document.createElement('canvas');
      c.width = W; c.height = H;
      const ctx = c.getContext('2d');
      ctx.drawImage(skyC, 0, 0, W, H);

      const ridges = isLight
        ? [
            { seed: 4.1, baseY: 0.78, amp: 0.14, col0: 'rgba(64,132,158,0.52)', col1: 'rgba(42,108,136,0.84)', rim: 'rgba(205,244,255,0.48)' },
            { seed: 11.4, baseY: 0.88, amp: 0.11, col0: 'rgba(24,84,112,0.86)', col1: 'rgba(14,56,78,0.97)', rim: 'rgba(130,224,248,0.36)' },
          ]
        : [
            { seed: 4.1, baseY: 0.76, amp: 0.15, col0: 'rgba(8,40,62,0.74)', col1: 'rgba(3,18,32,0.95)', rim: 'rgba(104,200,232,0.30)' },
            { seed: 11.4, baseY: 0.88, amp: 0.11, col0: 'rgba(4,20,34,0.94)', col1: 'rgba(2,8,15,1)', rim: 'rgba(128,226,255,0.24)' },
          ];
      ridges.forEach(L => {
        const pts = [];
        for (let i = 0; i <= 280; i++) {
          const u = i / 280;
          const roll = fbm(u * 4.5 + L.seed, L.seed, 4);
          const jag = 1 - Math.abs(fbm(u * 10.2 + L.seed * 1.7, 0.9, 3) * 2 - 1);
          pts.push([u * W, Math.max(40, Math.min(H - 2, H * (L.baseY - (roll * 0.55 + jag * 0.45 - 0.35) * L.amp)))]);
        }
        ctx.beginPath();
        ctx.moveTo(0, H);
        pts.forEach(([px, py]) => ctx.lineTo(px, py));
        ctx.lineTo(W, H);
        ctx.closePath();
        const sg = ctx.createLinearGradient(0, H * (L.baseY - L.amp), 0, H);
        sg.addColorStop(0, L.col0);
        sg.addColorStop(1, L.col1);
        ctx.fillStyle = sg;
        ctx.fill();

        ctx.beginPath();
        pts.forEach(([px, py], i) => (i === 0 ? ctx.moveTo(px, py) : ctx.lineTo(px, py)));
        ctx.strokeStyle = L.rim;
        ctx.lineWidth = 1.25;
        ctx.stroke();
      });
      return c;
    }

    _buildRoyalSceneCache(isLight) {
      const sW = 800, sH = 460;
      const c = document.createElement('canvas');
      c.width = sW; c.height = sH;
      const ctx = c.getContext('2d');
      const img = ctx.createImageData(sW, sH);
      const d = img.data;
      for (let y = 0; y < sH; y++) {
        const ny = y / sH;
        for (let x = 0; x < sW; x++) {
          const nx = x / sW;
          const halo = Math.exp(-((nx - 0.56) ** 2 * 2.5 + (ny - 0.36) ** 2 * 3.2));
          const warp = fbm(nx * 3.2 + 2.4, ny * 3.2 + 0.7, 4);
          const veinBase = Math.sin((nx * 2.6 + ny * 1.4 + warp * 3.3) * Math.PI);
          const goldVein = Math.exp(-Math.abs(veinBase) * 32.0) * (0.5 + 0.5 * fbm(nx * 13, ny * 13, 3));
          const subVein = Math.exp(-Math.abs(fbm(nx * 7.2 - warp * 1.4, ny * 6.4 + 1.1, 4) * 2 - 1) * 22.0) * 0.5;
          const stoneGrain = (fbm(nx * 14, ny * 14, 3) - 0.5) * 0.14;
          let r, g, b;
          if (isLight) {
            const base = 242 - Math.abs(nx - 0.5) * 18 - ny * 14 + halo * 12 + stoneGrain * 30;
            r = base + goldVein * 28 - subVein * 14;
            g = base - 6 + goldVein * 12 - subVein * 18;
            b = base - 20 - goldVein * 44 - subVein * 22;
          } else {
            const base = 8 + halo * 16 + stoneGrain * 24;
            r = base * 1.05 + goldVein * 212 + subVein * 68;
            g = base * 0.92 + goldVein * 162 + subVein * 48;
            b = base * 0.98 + goldVein * 74 + subVein * 26;
          }
          const idx = (y * sW + x) * 4;
          d[idx] = Math.max(0, Math.min(255, r));
          d[idx + 1] = Math.max(0, Math.min(255, g));
          d[idx + 2] = Math.max(0, Math.min(255, b));
          d[idx + 3] = 255;
        }
      }
      ctx.putImageData(img, 0, 0);
      return c;
    }

    _buildCosmicLightCache() {
      const sW = 720, sH = 420;
      const skyC = document.createElement('canvas');
      skyC.width = sW; skyC.height = sH;
      const sctx = skyC.getContext('2d');
      const img = sctx.createImageData(sW, sH);
      const d = img.data;
      for (let y = 0; y < sH; y++) {
        const ny = y / sH;
        for (let x = 0; x < sW; x++) {
          const nx = x / sW;
          const sun = Math.exp(-((nx - 0.72) ** 2 * 3.8 + (ny - 0.22) ** 2 * 5.2));
          const cloud = Math.max(0, fbm(nx * 4.5 + 1.1, ny * 3.6 + 2.3, 4) - 0.42) * 1.6;
          const idx = (y * sW + x) * 4;
          d[idx] = Math.min(255, 246 - ny * 24 + sun * 18 + cloud * 10);
          d[idx + 1] = Math.min(255, 241 - ny * 30 + sun * 12 + cloud * 9);
          d[idx + 2] = Math.min(255, 232 - ny * 36 + cloud * 8);
          d[idx + 3] = 255;
        }
      }
      sctx.putImageData(img, 0, 0);

      const W = Math.min(1920, Math.max(960, Math.floor(this.w)));
      const H = Math.min(1080, Math.max(540, Math.floor(this.h)));
      const c = document.createElement('canvas');
      c.width = W; c.height = H;
      const ctx = c.getContext('2d');
      ctx.drawImage(skyC, 0, 0, W, H);
      [
        { seed: 2.3, baseY: 0.66, amp: 0.14, col0: 'rgba(196,184,166,0.58)', col1: 'rgba(218,208,194,0.88)', rim: 'rgba(255,244,218,0.65)' },
        { seed: 8.7, baseY: 0.77, amp: 0.12, col0: 'rgba(164,150,128,0.74)', col1: 'rgba(194,182,164,0.95)', rim: 'rgba(255,235,190,0.45)' },
        { seed: 14.2, baseY: 0.88, amp: 0.09, col0: 'rgba(128,114,94,0.88)', col1: 'rgba(154,140,118,0.98)', rim: 'rgba(242,208,142,0.38)' },
      ].forEach(L => {
        const pts = [];
        for (let i = 0; i <= 260; i++) {
          const u = i / 260;
          const roll = fbm(u * 3.8 + L.seed, L.seed * 0.5, 4);
          const peak = 1 - Math.abs(fbm(u * 7.2 + L.seed * 1.4, 0.7, 3) * 2 - 1);
          pts.push([u * W, H * (L.baseY - (roll * 0.55 + peak * 0.45 - 0.36) * L.amp)]);
        }
        ctx.beginPath();
        ctx.moveTo(0, H);
        pts.forEach(([px, py]) => ctx.lineTo(px, py));
        ctx.lineTo(W, H);
        ctx.closePath();
        const lg = ctx.createLinearGradient(0, H * (L.baseY - L.amp), 0, H);
        lg.addColorStop(0, L.col0);
        lg.addColorStop(1, L.col1);
        ctx.fillStyle = lg;
        ctx.fill();
        ctx.beginPath();
        pts.forEach(([px, py], idx) => (idx === 0 ? ctx.moveTo(px, py) : ctx.lineTo(px, py)));
        ctx.strokeStyle = L.rim;
        ctx.lineWidth = 1.2;
        ctx.stroke();
      });
      return c;
    }

    _drawGlowMotes(ctx, w, h, t, dt, spriteKey, alphaScale = 0.55, driftMode = 'float') {
      const sprite = this.glowSprites[spriteKey] || this.glowSprites.gold;
      ctx.save();
      if (!this.light) ctx.globalCompositeOperation = 'screen';
      for (const m of this.motes) {
        if (!this.staticMode) {
          const vx = driftMode === 'bubble' ? Math.sin(t + m.ph) * 0.002 : m.vx * 1.15;
          const vy = driftMode === 'bubble' ? m.vy * 1.25 : m.vy;
          m.x = ((m.x + vx * dt * this.speedCur) % 1 + 1) % 1;
          m.y = ((m.y + vy * dt * this.speedCur) % 1 + 1) % 1;
        }
        const mx = m.x * w + this.mxSmooth * 22 * m.depth;
        const my = m.y * h + this.mySmooth * 14 * m.depth;
        const tw = 0.28 + 0.72 * (0.5 + 0.5 * Math.sin(t * 1.55 + m.ph));
        const sz = (6 + m.r * 5.2) * (0.85 + tw * 0.35);
        ctx.globalAlpha = Math.min(0.95, tw * alphaScale * this.brightCur);
        ctx.drawImage(sprite, mx - sz * 0.5, my - sz * 0.5, sz, sz);
      }
      ctx.restore();
    }

    _drawNatureScene(ctx, w, h, t, dt) {
      const bgTex = this._getSceneTex('nature');
      if (bgTex) {
        const px = -w * 0.03 + this.mxSmooth * 12;
        const py = -h * 0.02 + this.mySmooth * 8;
        ctx.drawImage(bgTex, px, py, w * 1.06, h * 1.05);
      }

      // Soft volumetric sunlight / moonlight shafts drifting cleanly across the canopy
      ctx.save();
      ctx.globalCompositeOperation = this.light ? 'soft-light' : 'screen';
      for (let i = 0; i < 3; i++) {
        const bx = w * (0.28 + i * 0.24) + Math.sin(t * 0.14 + i * 1.9) * 36 + this.mxSmooth * (10 + i * 4);
        const rayG = ctx.createLinearGradient(bx, 0, bx + w * 0.12, h * 0.85);
        if (this.light) {
          rayG.addColorStop(0, 'rgba(255, 244, 198, 0.32)');
          rayG.addColorStop(0.65, 'rgba(220, 240, 208, 0.08)');
          rayG.addColorStop(1, 'rgba(255, 255, 255, 0)');
        } else {
          rayG.addColorStop(0, 'rgba(138, 224, 174, 0.11)');
          rayG.addColorStop(0.6, 'rgba(72, 168, 122, 0.04)');
          rayG.addColorStop(1, 'rgba(0, 0, 0, 0)');
        }
        ctx.fillStyle = rayG;
        ctx.beginPath();
        ctx.moveTo(bx - w * 0.04, 0);
        ctx.lineTo(bx + w * 0.08, 0);
        ctx.lineTo(bx + w * 0.24, h * 0.92);
        ctx.lineTo(bx + w * 0.02, h * 0.92);
        ctx.closePath();
        ctx.fill();
      }
      ctx.restore();

      // Flowing mountain mist banks between the pine ridges
      if (this.mistTex) {
        ctx.save();
        ctx.globalCompositeOperation = this.light ? 'soft-light' : 'screen';
        ctx.globalAlpha = this.light ? 0.38 : 0.28;
        const mw = Math.max(w, 640);
        const drift = (((t * 14) % mw) + mw) % mw;
        ctx.drawImage(this.mistTex, -drift, h * 0.64, mw, h * 0.22);
        ctx.drawImage(this.mistTex, mw - drift, h * 0.64, mw, h * 0.22);
        ctx.restore();
      }

      this._drawGlowMotes(ctx, w, h, t, dt, this.light ? 'warm' : 'emerald', this.light ? 0.44 : 0.62);
    }

    _drawOceanScene(ctx, w, h, t, dt) {
      const bgTex = this._getSceneTex('ocean');
      if (bgTex) {
        const px = -w * 0.03 + this.mxSmooth * 12;
        const py = -h * 0.02 + this.mySmooth * 8;
        ctx.drawImage(bgTex, px, py, w * 1.06, h * 1.05);
      }

      // Volumetric sunlight rays slicing downward through water
      ctx.save();
      ctx.globalCompositeOperation = this.light ? 'soft-light' : 'screen';
      for (let i = 0; i < 4; i++) {
        const rx = w * (0.18 + i * 0.21) + Math.sin(t * 0.22 + i * 1.6) * 28 + this.mxSmooth * 10;
        const rg = ctx.createLinearGradient(rx, 0, rx + 30, h * 0.85);
        rg.addColorStop(0, this.light ? 'rgba(255,255,255,0.28)' : 'rgba(130, 228, 255, 0.14)');
        rg.addColorStop(0.65, this.light ? 'rgba(120,210,235,0.08)' : 'rgba(56, 168, 210, 0.04)');
        rg.addColorStop(1, 'rgba(0,0,0,0)');
        ctx.fillStyle = rg;
        ctx.beginPath();
        ctx.moveTo(rx - 22, 0);
        ctx.lineTo(rx + 28, 0);
        ctx.lineTo(rx + w * 0.09, h * 0.88);
        ctx.lineTo(rx - w * 0.05, h * 0.88);
        ctx.closePath();
        ctx.fill();
      }
      ctx.restore();

      // Live animated specular caustic shimmer ribbons near the upper ocean surface
      ctx.save();
      ctx.globalCompositeOperation = 'screen';
      for (let i = 0; i < 18; i++) {
        const yFrac = 0.04 + (i / 18) * 0.24;
        const py = yFrac * h + this.mySmooth * 6;
        const sw = w * (0.06 + (1 - yFrac * 2) * 0.16);
        const sx = w * (0.56 + Math.sin(t * 0.7 + i * 1.9) * 0.18) + this.mxSmooth * 12;
        const a = (1 - yFrac * 3.2) * (0.12 + 0.08 * Math.sin(t * 1.4 + i));
        if (a <= 0.01) continue;
        ctx.strokeStyle = this.light
          ? `rgba(255, 255, 255, ${(a * 1.4).toFixed(3)})`
          : `rgba(148, 232, 255, ${a.toFixed(3)})`;
        ctx.lineWidth = 1.1 + (1 - yFrac * 3);
        ctx.beginPath();
        ctx.moveTo(sx - sw * 0.5, py);
        ctx.lineTo(sx + sw * 0.5, py);
        ctx.stroke();
      }
      ctx.restore();

      // Gentle drifting seabed silt/caustic mist + rising glowing micro-bubbles
      if (this.mistTex) {
        ctx.save();
        ctx.globalCompositeOperation = 'screen';
        ctx.globalAlpha = this.light ? 0.18 : 0.24;
        const mw = Math.max(w, 640);
        const drift = (((t * 11) % mw) + mw) % mw;
        ctx.drawImage(this.mistTex, -drift, h * 0.04, mw, h * 0.18);
        ctx.drawImage(this.mistTex, mw - drift, h * 0.04, mw, h * 0.18);
        ctx.restore();
      }
      this._drawGlowMotes(ctx, w, h, t, dt, this.light ? 'teal' : 'aqua', this.light ? 0.44 : 0.68, 'bubble');
    }

    _drawRoyalScene(ctx, w, h, t, dt) {
      const bgTex = this._getSceneTex('royal');
      if (bgTex) {
        const px = -w * 0.03 + this.mxSmooth * 10;
        const py = -h * 0.02 + this.mySmooth * 7;
        ctx.drawImage(bgTex, px, py, w * 1.06, h * 1.05);
      }

      // Soft sweeping imperial candlelight chiaroscuro sheen across the marble veins
      ctx.save();
      ctx.globalCompositeOperation = this.light ? 'soft-light' : 'screen';
      const glowX = w * (0.56 + Math.sin(t * 0.16) * 0.08) + this.mxSmooth * 24;
      const glowY = h * (0.36 + Math.cos(t * 0.13) * 0.06) + this.mySmooth * 16;
      const gg = ctx.createRadialGradient(glowX, glowY, 12, glowX, glowY, Math.max(w, h) * 0.55);
      gg.addColorStop(0, this.light ? 'rgba(255, 240, 200, 0.34)' : 'rgba(223, 185, 110, 0.14)');
      gg.addColorStop(0.5, this.light ? 'rgba(223, 185, 110, 0.10)' : 'rgba(165, 116, 44, 0.05)');
      gg.addColorStop(1, 'rgba(0, 0, 0, 0)');
      ctx.fillStyle = gg;
      ctx.fillRect(0, 0, w, h);
      ctx.restore();

      if (this.terrainCache && !this.light) {
        const th = h * 0.22;
        ctx.save();
        ctx.globalAlpha = 0.62;
        ctx.drawImage(this.terrainCache, -14 + this.mxSmooth * 6, h - th + 4, w + 28, th);
        ctx.restore();
      }

      this._drawGlowMotes(ctx, w, h, t, dt, this.light ? 'warm' : 'gold', this.light ? 0.38 : 0.64);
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
        const bgTex = this._getSceneTex('cosmic_light');
        if (bgTex) {
          ctx.drawImage(bgTex, -w * 0.03 + this.mxSmooth * 10, -h * 0.02 + this.mySmooth * 7, w * 1.06, h * 1.05);
        }
        if (this.mistTex) {
          ctx.save();
          ctx.globalCompositeOperation = 'soft-light';
          ctx.globalAlpha = 0.34;
          const mw = Math.max(w, 640);
          const drift = (((t * 12) % mw) + mw) % mw;
          ctx.drawImage(this.mistTex, -drift, h * 0.68, mw, h * 0.18);
          ctx.drawImage(this.mistTex, mw - drift, h * 0.68, mw, h * 0.18);
          ctx.restore();
        }
        this._drawGlowMotes(ctx, w, h, t, dt, 'warm', 0.35);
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
