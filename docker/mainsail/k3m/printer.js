// Mainsail for the printer that is there. When a printer of the other model answers, Moonraker starts
// again with the data of that one, see docker/moonraker/k3m_printer.py. Mainsail would keep the name and
// the settings of the one before in this tab, so it is loaded again. The page of the filament box has
// another address when a box of the other generation is in use.
'use strict';
(() => {
    const BOXES = ['/embed/ace-pro', '/embed/ace-2-pro'];
    let known;

    async function look() {
        if (document.hidden) return;
        let now;
        try {
            const reply = await fetch('/server/k3m/printer');
            if (!reply.ok) return;      // Moonraker starts
            now = (await reply.json()).result;
        } catch { return; }
        const before = known;
        known = now;
        if (now.page && BOXES.includes(location.pathname) && location.pathname !== now.page) location.replace(now.page);
        else if (before && before.model !== now.model) location.reload();
    }
    look();
    setInterval(look, 5000);
    document.addEventListener('visibilitychange', look);
})();
