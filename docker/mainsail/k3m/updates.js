// Asks for an update of the printer in a dialog, see update-dialog.js, and shows a banner above Mainsail when the
// server is not the newest one or something needs a look. What it says comes from docker/moonraker/k3m_updates.py.
// × hides a banner until there is something newer.
'use strict';
(() => {
    const TEXTS = {
        en: {
            server: (now, newest) => `There is a new version of K3M LAN Klipper (${now} → ${newest}).`,
            how: 'Not during a print, on the server:',
            blocked: (version) => `There is a new firmware for the printer, ${version}. Do not update yet: no release of Rinkhals fits it. Without Rinkhals the printer would have no SSH and no tunnel.`,
            login: 'The server cannot log in to the printer any more, because its password or its key has changed. It has stopped looking for updates.',
            config: (files) => `The update could not put its new parts into your config, because you have changed the same lines. New functions may be missing. ${files}`,
            help: 'What to do',
            setup: 'Page "Setup"', news: 'What is new', close: 'Hide',
        },
        de: {
            server: (now, newest) => `Es gibt eine neue Version von K3M LAN Klipper (${now} → ${newest}).`,
            how: 'Nicht während eines Drucks, auf dem Server:',
            blocked: (version) => `Es gibt eine neue Firmware für den Drucker, ${version}. Noch nicht aktualisieren: Kein Rinkhals-Release passt dazu. Ohne Rinkhals hätte der Drucker kein SSH und keinen Tunnel.`,
            login: 'Der Server kommt nicht mehr auf den Drucker, weil sich sein Passwort oder sein Schlüssel geändert hat. Er sucht nicht mehr nach Updates.',
            config: (files) => `Das Update konnte seine neuen Teile nicht in deine Konfiguration einbauen, weil du dieselben Zeilen geändert hast. Neue Funktionen fehlen vielleicht. ${files}`,
            help: 'Was tun',
            setup: 'Seite „Setup“', news: 'Was ist neu', close: 'Ausblenden',
        },
    };
    const T = TEXTS[navigator.language.startsWith('de') ? 'de' : 'en'];
    const HIDDEN = 'k3m-updates-hidden';
    const LATER = 'k3m-update-later';    // until when this browser does not ask
    const HOURS = 12;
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
        const { server, config, printer } = answer, command = document.createElement('code');
        command.textContent = 'git pull && docker compose up -d';
        command.style.cssText = 'background:#0005;color:inherit;padding:2px 6px;user-select:all';
        banner('server', server.newest, server.update && [
            T.server(server.now, server.newest), T.how, command,
            link(T.news, `${REPO}/compare/${server.now}...${server.newest}`, true)]);
        const blocked = printer?.offers.blocked?.version, setup = link(T.setup, '/setup/index.html');
        banner('blocked', blocked, blocked && [T.blocked(blocked)]);
        const halted = ['password', 'default_password', 'hostkey'].includes(printer?.error?.code);
        banner('login', String(printer?.checked), halted && [T.login, setup]);
        const files = Object.entries(config).map(([name, lines]) => `${name}: ${lines.join(' | ')}`).join('; ');
        banner('config', files, files && [T.config(files), link(T.help, `${REPO}#everyday-use`, true)]);
        await askFor(answer);
    }

    async function prints() {
        try {
            const reply = await fetch('/printer/objects/query?print_stats');
            return ['printing', 'paused'].includes((await reply.json()).result.status.print_stats.state);
        } catch { return false; }       // Klipper is not there. The server looks again before it begins
    }

    // The dialog. Not for a test release of Rinkhals: those are only on the page "Setup"
    async function askFor({ server, app, printer }) {
        const parts = {}, skipped = printer?.skipped || {};
        // A newer server brings a newer app, so that one goes first
        if (app.update && !server.update && skipped.app !== app.newest) parts.app = app;
        const offer = printer?.offers.stable, news = offer && ['rinkhals', 'firmware'].filter((name) => offer[name]);
        const version = news?.map((name) => offer[name].version).join(' ');
        if (offer && skipped.printer !== version && news.every((name) => printer.parts.includes(name))) {
            for (const name of news) parts[name] = window.k3mUpdate.part(name, offer, printer.installed);
        }
        if (!Object.keys(parts).length || Date.now() < Number(localStorage.getItem(LATER))
            || window.k3mUpdate.isOpen() || await prints()) return;
        window.k3mUpdate.open({
            parts, saved: Boolean(printer?.saved),
            later: () => localStorage.setItem(LATER, Date.now() + HOURS * 3600 * 1000),
            skip: () => window.k3mUpdate.ask({ action: 'skip', versions: {
                ...parts.app && { app: app.newest }, ...(parts.rinkhals || parts.firmware) && { printer: version }
            } })
        });
    }
    window.k3mUpdate.resume().then(look);
    setInterval(look, 10 * 60 * 1000);
})();
