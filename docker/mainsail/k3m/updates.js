// A banner above Mainsail when the server or the app on the printer is not the newest one. What
// it shows comes from docker/moonraker/k3m_updates.py. × hides it until there is something newer.
'use strict';
(() => {
    const TEXTS = {
        en: {
            server: (now, newest) => `There is a new version of K3M LAN Klipper (${now} → ${newest}).`,
            how: 'Not during a print, on the server:',
            app: (now, newest) => now === '0' ? 'The app on the printer is outdated.'
                : `The app on the printer is outdated (${now} → ${newest}).`,
            config: (files) => `The update could not put its new parts into your config, because you have changed the same lines. New functions may be missing. ${files}`,
            help: 'What to do',
            setup: 'Update it on the page "Setup"', news: 'What is new', close: 'Hide',
        },
        de: {
            server: (now, newest) => `Es gibt eine neue Version von K3M LAN Klipper (${now} → ${newest}).`,
            how: 'Nicht während eines Drucks, auf dem Server:',
            app: (now, newest) => now === '0' ? 'Die App auf dem Drucker ist veraltet.'
                : `Die App auf dem Drucker ist veraltet (${now} → ${newest}).`,
            config: (files) => `Das Update konnte seine neuen Teile nicht in deine Konfiguration einbauen, weil du dieselben Zeilen geändert hast. Neue Funktionen fehlen vielleicht. ${files}`,
            help: 'Was tun',
            setup: 'Auf der Seite „Setup“ aktualisieren', news: 'Was ist neu', close: 'Ausblenden',
        },
    };
    const T = TEXTS[navigator.language.startsWith('de') ? 'de' : 'en'];
    const HIDDEN = 'k3m-updates-hidden';
    const REPO = 'https://github.com/upchui/k3m-lan-klipper';

    function link(text, href, other) {
        const a = document.createElement('a');
        Object.assign(a, { textContent: text, href });
        if (other) Object.assign(a, { target: '_blank', rel: 'noopener' });
        a.style.cssText = 'color:inherit;font-weight:bold';
        return a;
    }

    // Above the panels, below Mainsail's own bar. That is only there once Mainsail has started
    const place = document.createElement('div');
    setInterval(() => {
        if (!place.isConnected) document.querySelector('.v-main__wrap')?.prepend(place);
    }, 1000);

    function banner(id, version, parts) {
        const key = `${HIDDEN}-${id}`;
        place.querySelector(`#k3m-update-${id}`)?.remove();
        if (!parts || localStorage.getItem(key) === version) return;
        const line = document.createElement('div'), close = document.createElement('button');
        line.id = `k3m-update-${id}`;
        line.style.cssText = 'display:flex;flex-wrap:wrap;gap:4px 12px;align-items:center;'
            + 'padding:8px 14px;background:#8a5300;color:#fff;font:14px Roboto,sans-serif';
        close.textContent = '×';
        close.title = close.ariaLabel = T.close;
        close.style.cssText = 'margin-left:auto;font-size:22px;line-height:1;color:inherit;background:none;'
            + 'border:0;cursor:pointer;padding:0 6px';
        close.onclick = () => { localStorage.setItem(key, version); line.remove(); };
        line.append(...parts, close);
        place.append(line);
    }

    async function look() {
        let answer;
        try {
            const reply = await fetch('/server/k3m/updates');
            if (!reply.ok) return;      // not logged in, or Moonraker starts
            answer = (await reply.json()).result;
        } catch { return; }
        const { server, app, config } = answer, command = document.createElement('code');
        command.textContent = 'git pull && docker compose up -d';
        command.style.cssText = 'background:#0005;color:inherit;padding:2px 6px;user-select:all';
        banner('server', server.newest, server.update && [
            T.server(server.now, server.newest), T.how, command,
            link(T.news, `${REPO}/compare/${server.now}...${server.newest}`, true)]);
        banner('app', app.newest, app.update && [
            T.app(app.now, app.newest), link(T.setup, '/setup/index.html')]);
        const files = Object.entries(config).map(([name, lines]) => `${name}: ${lines.join(' | ')}`).join('; ');
        banner('config', files, files && [T.config(files), link(T.help, `${REPO}#everyday-use`, true)]);
    }
    look();
    setInterval(look, 10 * 60 * 1000);
})();
