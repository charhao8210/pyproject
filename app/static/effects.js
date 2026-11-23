// Click bursts on Run/Play and the optional Run/end sounds (Web Audio, no sound files).
window.DebuggerEffects = (() => {
    const BURST_COLORS = ["#f2dc52", "#fab387", "#a6e3a1", "#8ea8f5"];
    const BURST_STREAKS = 14;
    const BURST_MS = 400;
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    let audio = null;

    // Short streaks fly out from the click point and fade (mockup particles-G.png).
    function burst(event) {
        if (reducedMotion.matches) return;
        const box = event.currentTarget.getBoundingClientRect();
        // A keyboard "click" has no pointer position: start from the button's centre.
        const x = event.detail ? event.clientX : box.left + box.width / 2;
        const y = event.detail ? event.clientY : box.top + box.height / 2;
        const canvas = document.createElement("canvas");
        canvas.className = "click-burst";
        const ratio = window.devicePixelRatio || 1;
        canvas.width = innerWidth * ratio;
        canvas.height = innerHeight * ratio;
        document.body.append(canvas);
        const context = canvas.getContext("2d");
        context.scale(ratio, ratio);
        context.lineCap = "round";
        const angles = Array.from({length: BURST_STREAKS}, (_, k) => (k / BURST_STREAKS) * Math.PI * 2 + Math.random() * 0.3);
        const start = performance.now();
        const frame = (now) => {
            const t = Math.min(1, (now - start) / BURST_MS);
            const eased = 1 - (1 - t) ** 3;
            context.clearRect(0, 0, innerWidth, innerHeight);
            angles.forEach((angle, k) => {
                const color = BURST_COLORS[k % BURST_COLORS.length];
                const inner = 8 + 30 * eased;
                const outer = inner + 18 * (1 - t) + 4;
                const [x0, y0, x1, y1] = [inner, inner, outer, outer].map((r, i) => (i % 2 ? y + Math.sin(angle) * r : x + Math.cos(angle) * r));
                const gradient = context.createLinearGradient(x0, y0, x1, y1);
                gradient.addColorStop(0, "rgba(0, 0, 0, 0)");
                gradient.addColorStop(1, color);
                context.globalAlpha = 1 - t;
                context.strokeStyle = gradient;
                context.lineWidth = 2.5;
                context.shadowColor = color;
                context.shadowBlur = 8;
                context.beginPath();
                context.moveTo(x0, y0);
                context.lineTo(x1, y1);
                context.stroke();
            });
            if (t < 1) requestAnimationFrame(frame);
            else canvas.remove();
        };
        requestAnimationFrame(frame);
    }

    function tone(frequency, {at = 0, length = 0.08, type = "sine", volume = 0.12, slideTo = null} = {}) {
        audio ||= new AudioContext();
        if (audio.state === "suspended") audio.resume();
        const begin = audio.currentTime + at;
        const oscillator = audio.createOscillator();
        const gain = audio.createGain();
        oscillator.type = type;
        oscillator.frequency.setValueAtTime(frequency, begin);
        if (slideTo) oscillator.frequency.exponentialRampToValueAtTime(slideTo, begin + length);
        // Hold the volume for most of the note, then fade, so a 1 s sound is heard for about 1 s
        // (an exponential fade from the start left only the first ~0.2 s audible).
        gain.gain.setValueAtTime(0, begin);
        gain.gain.linearRampToValueAtTime(volume, begin + 0.01);
        gain.gain.setValueAtTime(volume, begin + length * 0.6);
        gain.gain.exponentialRampToValueAtTime(0.0001, begin + length);
        oscillator.connect(gain).connect(audio.destination);
        oscillator.start(begin);
        oscillator.stop(begin + length);
    }

    // Every sound lasts SOUND_SECONDS from its first note to the end of its fade (the user's choice).
    const SOUND_SECONDS = 1;

    // Run gave a trace that completed: two rising notes. Any error (CE, RE, TLE): the same two notes falling, an octave lower so it sounds deep.
    function compileSound(ok) {
        (ok ? [660, 990] : [330, 220]).forEach((frequency, i) => tone(frequency, {at: i * 0.15, length: SOUND_SECONDS - i * 0.15}));
    }

    // Played on reaching the last step: AC a rising chord, any error the same falling notes as at Run (the user's choice).
    function resultSound(status) {
        if (status !== "completed") return compileSound(false);
        [523, 659, 784].forEach((frequency, i) => tone(frequency, {at: i * 0.09, length: SOUND_SECONDS - i * 0.09, type: "triangle"}));
    }

    return {burst, compileSound, resultSound};
})();
