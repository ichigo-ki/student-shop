(function () {
    const canvas = document.getElementById('snow-canvas');
    if (!canvas) return;

    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const prefersReducedMotion =
        window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let flakes = [];
    let rafId = null;
    let width = 0;
    let height = 0;

    function isEnabled() {
        return (
            document.documentElement.getAttribute('data-christmas') === 'on' &&
            !prefersReducedMotion &&
            !document.hidden
        );
    }

    function resize() {
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        width = window.innerWidth || document.documentElement.clientWidth || 0;
        height = window.innerHeight || document.documentElement.clientHeight || 0;
        if (!width || !height) return;

        canvas.width = Math.floor(width * dpr);
        canvas.height = Math.floor(height * dpr);
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    function createFlakes() {
        if (!width || !height) return;
        const count = Math.min(95, Math.max(35, Math.floor((width * height) / 26000)));
        flakes = Array.from({ length: count }, function () {
            return {
                x: Math.random() * width,
                y: Math.random() * height,
                r: 1.4 + Math.random() * 2.8,
                speedY: 0.55 + Math.random() * 1.15,
                drift: (Math.random() - 0.5) * 0.5,
                phase: Math.random() * Math.PI * 2,
                opacity: 0.35 + Math.random() * 0.55
            };
        });
    }

    function stopAnimation() {
        if (rafId) {
            window.cancelAnimationFrame(rafId);
            rafId = null;
        }
        if (width && height) {
            ctx.clearRect(0, 0, width, height);
        }
    }

    function draw() {
        if (!isEnabled()) {
            stopAnimation();
            return;
        }

        ctx.clearRect(0, 0, width, height);

        for (let i = 0; i < flakes.length; i += 1) {
            const f = flakes[i];
            f.phase += 0.015;
            f.y += f.speedY;
            f.x += Math.sin(f.phase) * 0.35 + f.drift;

            if (f.y > height + 8) {
                f.y = -8;
                f.x = Math.random() * width;
            }
            if (f.x > width + 8) f.x = -8;
            if (f.x < -8) f.x = width + 8;

            ctx.beginPath();
            ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
            ctx.fillStyle = 'rgba(240, 247, 255, ' + f.opacity.toFixed(2) + ')';
            ctx.fill();
        }

        rafId = window.requestAnimationFrame(draw);
    }

    function sync() {
        resize();
        if (!flakes.length) createFlakes();

        if (isEnabled()) {
            if (!rafId) {
                rafId = window.requestAnimationFrame(draw);
            }
        } else {
            stopAnimation();
        }
    }

    window.addEventListener('resize', function () {
        resize();
        createFlakes();
    });

    window.addEventListener('student-shop:christmas-change', sync);
    document.addEventListener('visibilitychange', sync);

    sync();
})();