// The three speeds of the printer's screen, below the slider for the speed in the panel
// "Toolhead". They are Klipper's speed factor (M220), so slider, screen and buttons agree.
'use strict';
(() => {
    const de = navigator.language.startsWith('de');
    // What the screen sets. docker/klipper/screen/status.py has the same limits in between
    const MODES = [
        [de ? 'Leise' : 'Quiet', 50, 0],
        [de ? 'Normal' : 'Standard', 100, .85],
        [de ? 'Schnell' : 'Sport', 130, 1.15],
    ];

    const row = document.createElement('div');
    row.id = 'k3m-speed';
    row.role = 'group';
    row.ariaLabel = de ? 'Druckgeschwindigkeit' : 'Print speed';
    row.style.cssText = 'display:flex;gap:8px;margin-top:8px';
    const buttons = MODES.map(([name, percent]) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = name;
        button.title = `${percent} %`;
        button.style.cssText = 'flex:1;min-width:0';
        button.onclick = () => choose(percent);
        return button;
    });
    row.append(...buttons);

    function show(factor) {
        const now = MODES.findLastIndex(([, , above]) => factor > above);
        const theme = document.querySelector('.v-application.theme--light') ? 'light' : 'dark';
        buttons.forEach((button, i) => {
            button.className = `v-btn v-btn--has-bg v-size--small theme--${theme}${i === now ? ' primary' : ''}`;
            button.ariaPressed = i === now;
        });
    }

    async function choose(percent) {
        show(percent / 100);
        // The answer only comes when Klipper gets to it, for example after heating
        await fetch(`/printer/gcode/script?script=${encodeURIComponent(`M220 S${percent}`)}`,
            { method: 'POST' }).catch(() => {});
        look();
    }

    async function look() {
        // The slider can be switched off in the panel, then this goes with it
        const place = [...document.querySelectorAll('.toolhead-control-panel ._tool-slider-subheader')]
            .at(-1)?.closest('.container');
        if (!place || document.hidden) return;
        try {
            const reply = await fetch('/printer/objects/query?gcode_move=speed_factor');
            if (!reply.ok) return row.remove();     // not logged in, or Klipper starts
            show((await reply.json()).result.status.gcode_move.speed_factor);
        } catch { return; }
        if (row.parentElement !== place) place.append(row);
    }
    look();
    setInterval(look, 2000);
})();
