// The dialog for updates of the printer, in Mainsail (updates.js) and on the page "Setup" (setup.js): what will
// happen, the button that starts it, and how far it is. The work is done by docker/klipper/setup/update.py.
'use strict';
window.k3mUpdate = (() => {
    const EN = {
        title: 'Update for the printer', running: 'The printer gets an update', done: 'The update is done', failed: 'The update did not work',
        parts: { app: 'Tunnel app', rinkhals: 'Rinkhals', firmware: 'Firmware' },
        changes: 'What is new in {}', order: 'What happens',
        plan: {
            check: 'The server checks that nothing prints and that the heaters are off.',
            app: 'The new tunnel app is put on the printer. All its settings stay.',
            appTunnel: 'The connection to Klipper is closed for that, and opened again.',
            load: 'The server loads and checks the package.', tunnel: 'The tunnel is closed, and the printer\'s own software takes over.',
            rinkhals: 'Rinkhals is installed, and the printer restarts. Your SSH password stays.',
            firmware: 'Anycubic\'s firmware is installed without its own restart, Rinkhals\' start block is checked, and the printer restarts.',
            end: 'The server looks at the versions, and opens the tunnel again if it was open.'
        },
        test: 'This needs a test release of Rinkhals, which may have faults.',
        power: 'Do not switch the printer off until this is done. Keep a USB stick ready, in case it does not come back: docs/rollback.md says how.',
        noPrint: 'Do not start a print on the touchscreen until then.', bedAsk: 'The last print is off the bed',
        untried: 'This project does not know this firmware yet. Klipper on the server or the touchscreen may not work with it.',
        testAsk: 'I know that this is a test release',
        login: 'The server needs the login of the printer for that. Save it once on the page "Setup".',
        setup: 'To the page "Setup"', details: 'More on the page "Setup"',
        now: 'Update now', later: 'Later', skip: 'Skip this version', close: 'Close', hide: 'Hide',
        lost: 'The server does not answer right now, this goes on by itself …',
        steps: {
            connect: 'Connect and look around', rinkhals: 'Wait until Rinkhals has started', cable: 'Connect through the cable',
            copy: 'Copy the tunnel app', stop: 'Close the tunnel, GoKlipper takes over', files: 'Put the app in place',
            settings: 'Set the app', start: 'Open the tunnel', server: 'Set the server', klipper: 'Klipper connects to the printer',
            load: 'Load and check the package: {}', send: 'Send the package to the printer: {}', package_check: 'The printer checks the package: {}',
            package_unpack: 'Unpack: {}', package_idle: 'Look whether the printer is idle', package_install: 'Install: {}', package_verify: 'Check the installation: {}',
            restart: 'The printer restarts', again: 'The printer was off in between, so once more: {}', verify: 'Check the versions', tunnel: 'Open the tunnel'
        },
        errors: {
            changed_offer: 'There is something newer by now. Load the page again.',
            host_not_allowed: 'The package would come from an unknown server: {}. Nothing was changed.', no_checksum: 'There is no checksum for this package ({}), so it is not installed.',
            damaged: 'The package is damaged ({}). Nothing was changed.', download: 'The package cannot be loaded: {}. Nothing was changed.',
            server_space: 'The server has too little free space for the package ({} MB).',
            package_space: 'The printer has too little free space: {}. Delete old print files. Nothing was changed.',
            package_transfer: 'The package did not arrive as it was sent. Nothing was changed.', package_unpack: 'The package cannot be unpacked. Nothing was changed.',
            package_version: 'The printer does not have the version that it should have: {}', package_script: 'The script in this package is not like the ones that are known, so it is not started. Nothing was changed.',
            package_password: 'The SSH password cannot be taken along. Nothing was changed.', package_printing: 'Somebody has started a print on the printer. Nothing was changed by this step.',
            package_heating: 'A heater of the printer is on. Nothing was changed by this step.', package_no_goklipper: 'The printer\'s own software does not answer. Nothing was changed by this step.',
            package_install: 'The installation has stopped ({}). The printer has kept the version from before.',
            package_incomplete: 'Do not switch the printer off! The firmware is only installed in part ({}). Get help with this message, see docs/rollback.md.',
            package_block: 'Do not switch the printer off! Rinkhals would not start after that. Get help with this message, see docs/rollback.md.',
            package_power: 'The printer went off during the installation, twice. See docs/rollback.md.',
            not_begun: 'The installation did not begin. Nothing was changed.', copy: 'The package does not get onto the printer.',
            lost: 'The printer has not answered for 20 minutes. If the installation had begun, it goes on without the server. See docs/rollback.md.',
            no_return: 'The printer does not come back after the restart. Switch it off and on once. If that does not help, see docs/rollback.md.',
            printing: 'Something is printing. Try again when it is done.', heating: 'A heater is on. Switch it off first.',
            no_goklipper: 'The printer\'s own software does not answer, so nobody knows whether it prints. Wait a minute, or switch the printer off and on.',
            no_login: 'No login is saved.', no_app: 'The tunnel app is not on this printer.', busy: 'Something else is still running.',
            password: 'The printer does not accept the saved password. Save it again on the page "Setup".',
            default_password: 'The printer does not accept the saved password. Save it again on the page "Setup".',
            hostkey: 'The printer identifies itself with another key than before. Go to the page "Setup".',
            unreachable: 'The printer does not answer.', refused: 'The printer does not offer SSH.', timeout: 'The printer takes too long to answer.',
            klipper: 'The tunnel is open, but Klipper is not ready: {}', start: 'The tunnel did not start. {}', stop: 'The tunnel cannot be closed.',
            internal: 'Something unexpected happened: {}'
        }
    };
    const DE = {
        title: 'Update für den Drucker', running: 'Der Drucker wird aktualisiert', done: 'Das Update ist fertig', failed: 'Das Update hat nicht geklappt',
        parts: { app: 'Tunnel-App', rinkhals: 'Rinkhals', firmware: 'Firmware' },
        changes: 'Was ist neu in {}', order: 'Was passiert',
        plan: {
            check: 'Der Server prüft, dass nichts druckt und die Heizungen aus sind.',
            app: 'Die neue Tunnel-App kommt auf den Drucker. Alle Einstellungen bleiben.',
            appTunnel: 'Die Verbindung zu Klipper wird dafür geschlossen und danach wieder geöffnet.',
            load: 'Der Server lädt das Paket und prüft es.', tunnel: 'Der Tunnel wird geschlossen, die eigene Software des Druckers übernimmt.',
            rinkhals: 'Rinkhals wird installiert, und der Drucker startet neu. Dein SSH-Passwort bleibt.',
            firmware: 'Anycubics Firmware wird installiert, ohne dass sie selbst neu startet. Der Start-Block von Rinkhals wird geprüft, dann startet der Drucker neu.',
            end: 'Der Server sieht nach, welche Versionen nun da sind, und öffnet den Tunnel wieder, wenn er offen war.'
        },
        test: 'Das geht nur mit einem Test-Release von Rinkhals, das Fehler haben kann.',
        power: 'Schalte den Drucker nicht aus, bis das fertig ist. Leg einen USB-Stick bereit, falls er nicht wiederkommt: docs/rollback.md erklärt den Weg.',
        noPrint: 'Starte bis dahin keinen Druck am Touchscreen.', bedAsk: 'Das letzte Modell ist vom Druckbett genommen',
        untried: 'Dieses Projekt kennt diese Firmware noch nicht. Klipper auf dem Server oder der Touchscreen funktionieren damit vielleicht nicht.',
        testAsk: 'Mir ist klar, dass das ein Test-Release ist',
        login: 'Dafür braucht der Server den Zugang zum Drucker. Speichere ihn einmal auf der Seite „Setup“.',
        setup: 'Zur Seite „Setup“', details: 'Mehr auf der Seite „Setup“',
        now: 'Jetzt aktualisieren', later: 'Später', skip: 'Diese Version überspringen', close: 'Schließen', hide: 'Ausblenden',
        lost: 'Der Server antwortet gerade nicht, es geht von selbst weiter …',
        steps: {
            connect: 'Verbinden und umsehen', rinkhals: 'Warten, bis Rinkhals gestartet ist', cable: 'Über das Kabel verbinden',
            copy: 'Tunnel-App kopieren', stop: 'Tunnel schließen, GoKlipper übernimmt', files: 'App einsetzen',
            settings: 'App einstellen', start: 'Tunnel öffnen', server: 'Server einstellen', klipper: 'Klipper verbindet sich mit dem Drucker',
            load: 'Paket laden und prüfen: {}', send: 'Paket zum Drucker übertragen: {}', package_check: 'Der Drucker prüft das Paket: {}',
            package_unpack: 'Entpacken: {}', package_idle: 'Nachsehen, ob der Drucker frei ist', package_install: 'Installieren: {}', package_verify: 'Installation prüfen: {}',
            restart: 'Der Drucker startet neu', again: 'Der Drucker war zwischendurch aus, deshalb noch einmal: {}', verify: 'Versionen prüfen', tunnel: 'Tunnel öffnen'
        },
        errors: {
            changed_offer: 'Inzwischen gibt es etwas Neueres. Lade die Seite neu.',
            host_not_allowed: 'Das Paket käme von einem unbekannten Server: {}. Es wurde nichts geändert.', no_checksum: 'Für dieses Paket gibt es keine Prüfsumme ({}), deshalb wird es nicht installiert.',
            damaged: 'Das Paket ist beschädigt ({}). Es wurde nichts geändert.', download: 'Das Paket lässt sich nicht laden: {}. Es wurde nichts geändert.',
            server_space: 'Auf dem Server ist zu wenig Platz für das Paket ({} MB).',
            package_space: 'Auf dem Drucker ist zu wenig Platz: {}. Lösche alte Druckdateien. Es wurde nichts geändert.',
            package_transfer: 'Das Paket ist nicht so angekommen, wie es gesendet wurde. Es wurde nichts geändert.', package_unpack: 'Das Paket lässt sich nicht entpacken. Es wurde nichts geändert.',
            package_version: 'Der Drucker hat nicht die Version, die er haben sollte: {}', package_script: 'Das Skript in diesem Paket ist anders als die bekannten, deshalb wird es nicht gestartet. Es wurde nichts geändert.',
            package_password: 'Das SSH-Passwort lässt sich nicht mitnehmen. Es wurde nichts geändert.', package_printing: 'Jemand hat am Drucker einen Druck gestartet. Dieser Schritt hat nichts geändert.',
            package_heating: 'Eine Heizung des Druckers ist an. Dieser Schritt hat nichts geändert.', package_no_goklipper: 'Die eigene Software des Druckers antwortet nicht. Dieser Schritt hat nichts geändert.',
            package_install: 'Die Installation wurde abgebrochen ({}). Der Drucker hat die Version von vorher behalten.',
            package_incomplete: 'Schalte den Drucker nicht aus! Die Firmware ist nur zum Teil installiert ({}). Hol dir Hilfe mit dieser Meldung, siehe docs/rollback.md.',
            package_block: 'Schalte den Drucker nicht aus! Rinkhals würde danach nicht mehr starten. Hol dir Hilfe mit dieser Meldung, siehe docs/rollback.md.',
            package_power: 'Der Drucker ging während der Installation zweimal aus. Siehe docs/rollback.md.',
            not_begun: 'Die Installation hat nicht begonnen. Es wurde nichts geändert.', copy: 'Das Paket kommt nicht auf den Drucker.',
            lost: 'Der Drucker antwortet seit 20 Minuten nicht. Hatte die Installation begonnen, läuft sie ohne den Server weiter. Siehe docs/rollback.md.',
            no_return: 'Der Drucker kommt nach dem Neustart nicht wieder. Schalte ihn einmal aus und ein. Hilft das nicht, siehe docs/rollback.md.',
            printing: 'Es wird gerade gedruckt. Versuch es danach noch einmal.', heating: 'Eine Heizung ist an. Schalte sie zuerst aus.',
            no_goklipper: 'Die eigene Software des Druckers antwortet nicht. Deshalb ist nicht klar, ob er druckt. Warte eine Minute, oder schalte den Drucker aus und wieder ein.',
            no_login: 'Es ist kein Zugang gespeichert.', no_app: 'Die Tunnel-App ist nicht auf diesem Drucker.', busy: 'Es läuft noch etwas anderes.',
            password: 'Der Drucker nimmt das gespeicherte Passwort nicht an. Speichere es auf der Seite „Setup“ neu.',
            default_password: 'Der Drucker nimmt das gespeicherte Passwort nicht an. Speichere es auf der Seite „Setup“ neu.',
            hostkey: 'Der Drucker weist sich mit einem anderen Schlüssel aus als bisher. Geh auf die Seite „Setup“.',
            unreachable: 'Der Drucker antwortet nicht.', refused: 'Der Drucker bietet kein SSH an.', timeout: 'Der Drucker braucht zu lange für eine Antwort.',
            klipper: 'Der Tunnel ist offen, aber Klipper ist nicht bereit: {}', start: 'Der Tunnel ist nicht gestartet. {}', stop: 'Der Tunnel lässt sich nicht schließen.',
            internal: 'Etwas Unerwartetes ist passiert: {}'
        }
    };
    const T = navigator.language.startsWith('de') ? DE : EN;
    const SEEN = 'k3m-update-seen';     // the job whose result this browser has shown
    const STYLE = `
        #k3m-update { position: fixed; inset: 0; z-index: 1000; background: #000a; display: flex; padding: 16px; overflow: auto; font: 15px/1.5 Roboto, sans-serif; }
        #k3m-update > div { margin: auto; width: 100%; max-width: 620px; box-sizing: border-box; background: #1e2229; color: #eee; border-radius: 12px; padding: 22px 26px; }
        #k3m-update h2 { margin: 0 0 12px; font-size: 21px; }
        #k3m-update h3 { margin: 14px 0 4px; font-size: 15px; }
        #k3m-update p, #k3m-update ol { margin: 8px 0; }
        #k3m-update ol { padding-left: 22px; }
        #k3m-update td { padding: 3px 18px 3px 0; }
        #k3m-update pre { white-space: pre-wrap; font: 13px/1.5 inherit; max-height: 200px; overflow: auto; background: #0003; padding: 10px; border-radius: 8px; }
        #k3m-update .warn, #k3m-update .bad, #k3m-update .good { padding: 9px 14px; border-radius: 8px; background: #573c10; }
        #k3m-update .bad { background: #6b2323; }
        #k3m-update .good { background: #1d5135; }
        #k3m-update .buttons { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 18px; }
        #k3m-update button, #k3m-update .buttons a { font: inherit; font-weight: 500; padding: 8px 16px; border: 0; border-radius: 8px; background: #3a414d; color: #fff; cursor: pointer; text-decoration: none; }
        #k3m-update .check { display: block; margin: 8px 0; }
        #k3m-update .main { background: #2563eb; }
        #k3m-update button:disabled { opacity: .4; cursor: default; }
        #k3m-update li.now { font-weight: bold; }
        #k3m-update li.done::after { content: " ✓"; color: #5fd38d; }
        #k3m-update li.failed::after { content: " ✗"; color: #ff8a8a; }`;

    function make(tag, values = {}, ...children) {
        const element = Object.assign(document.createElement(tag), values);
        element.append(...children.filter(Boolean));
        return element;
    }
    const fill = (text, value) => text.replace('{}', () => value || '').trim();
    const setupLink = (text) => make('a', { href: '/setup/index.html', textContent: text });
    const buttons = (...all) => make('div', { className: 'buttons' }, ...all);

    let box;
    function show(...children) {
        if (!document.getElementById('k3m-update-style')) {
            document.head.append(make('style', { id: 'k3m-update-style', textContent: STYLE }));
        }
        box ||= make('div', { id: 'k3m-update' }, make('div', { role: 'dialog', ariaModal: 'true' }));
        box.firstChild.replaceChildren(...children.filter(Boolean));
        if (!box.isConnected) document.body.append(box);
    }
    const close = () => box?.remove();
    const isOpen = () => Boolean(box?.isConnected);

    async function ask(body) {
        const reply = await fetch('/server/k3m/setup', body && {
            method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body)
        });
        if (!reply.ok) throw new Error(reply.status);
        return (await reply.json()).result;
    }
    const errorText = ({ code, detail }) => fill(T.errors[code] || `${code} {}`, detail);

    // What will happen, one line for each step
    function plan(parts) {
        const lines = [T.plan.check], packages = ['rinkhals', 'firmware'].filter((name) => parts[name]);
        if (packages.length) lines.push(T.plan.load);
        if (parts.app) lines.push(packages.length ? T.plan.app : `${T.plan.app} ${T.plan.appTunnel}`);
        if (packages.length) lines.push(T.plan.tunnel, ...packages.map((name) => T.plan[name]), T.plan.end);
        return lines;
    }
    // names: the parts that this update has
    const warnings = (names) => names.some((name) => name !== 'app') ? [T.power, T.noPrint] : [];

    // offer: { parts: { app, rinkhals, firmware: { now, newest, changes } }, test, saved, later, skip }
    function open(offer) {
        const { parts } = offer, names = Object.keys(T.parts).filter((name) => parts[name]);
        const rows = names.map((name) => make('tr', {}, make('td', { textContent: T.parts[name] }),
            make('td', {}, `${parts[name].now} → `, make('b', { textContent: parts[name].newest }))));
        const changes = names.filter((name) => parts[name].changes).map((name) => make('details', {},
            make('summary', { textContent: fill(T.changes, `${T.parts[name]} ${parts[name].newest}`) }),
            make('pre', { textContent: parts[name].changes })));
        const start = make('button', { className: 'main', textContent: T.now });
        // What only a person can say. The button waits for it
        const packages = names.some((name) => name !== 'app');
        const checks = [packages && T.bedAsk, offer.test && T.testAsk].filter(Boolean).map((text) => {
            const input = make('input', { type: 'checkbox', onchange: () => ready() });
            return { input, line: make('label', { className: 'check' }, input, ' ', text) };
        });
        const ready = () => { start.disabled = !checks.every(({ input }) => input.checked); };
        ready();
        const problem = make('p', { className: 'bad', hidden: true });
        start.onclick = async () => {
            start.disabled = true;
            problem.hidden = true;
            try {
                const { error, job } = await ask({
                    action: 'update', options: {
                        parts: names, test: Boolean(offer.test),
                        versions: Object.fromEntries(names.map((name) => [name, parts[name].newest]))
                    }
                });
                if (!error) return follow(job);
                problem.textContent = errorText(error);
            } catch { problem.textContent = T.lost; }
            problem.hidden = false;
            ready();
        };
        const button = (text, action) => action && make('button', { textContent: text, onclick: () => { close(); action(); } });
        show(make('h2', { textContent: T.title }), make('table', {}, ...rows), ...changes,
            make('h3', { textContent: T.order }), make('ol', {}, ...plan(parts).map((textContent) => make('li', { textContent }))),
            ...warnings(names).map((textContent) => make('p', { className: 'warn', textContent })),
            parts.firmware && !parts.firmware.tried && make('p', { className: 'warn', textContent: T.untried }),
            offer.test && make('p', { className: 'warn', textContent: T.test }), ...checks.map(({ line }) => line),
            !offer.saved && make('p', { className: 'warn', textContent: T.login }), problem,
            buttons(offer.saved ? start : Object.assign(setupLink(T.setup), { className: 'main' }),
                button(T.later, offer.later || (() => {})), button(T.skip, offer.skip)));
    }

    // How far it is, until its end. Another one may have been started since then
    let following;
    async function follow(job) {
        const id = job.id;
        if (following === id) return;
        following = id;
        for (let lost = false, hidden = false; ;) {
            if (job && !hidden) progress(job, lost, () => { hidden = true; });
            if (!job?.running && !lost) break;
            await new Promise((resolve) => setTimeout(resolve, 1000));
            try {
                job = (await ask()).job;
                lost = false;
                if (job?.id !== id) { close(); break; }
                if (!job.running) hidden = false;
            } catch { lost = true; }
        }
        following = null;
    }
    function progress(job, lost, hide) {
        const { running, error } = job;
        const state = (step) => step.done ? 'done' : running ? 'now' : 'failed';
        const notes = job.steps.flatMap((step) => step.notes);
        show(make('h2', { textContent: running ? T.running : error ? T.failed : T.done }),
            make('ol', {}, ...job.steps.map((step) => make('li', {
                className: state(step), textContent: fill(T.steps[step.name] || step.name, T.parts[step.detail] || step.detail)
                    + (step.percent && !step.done ? ` (${step.percent} %)` : '')
            }))),
            ...notes.map((note) => make('p', { className: 'warn', textContent: errorText(note) })),
            running && lost && make('p', { className: 'warn', textContent: T.lost }),
            ...(running ? warnings(job.parts || []) : []).map((textContent) => make('p', { className: 'warn', textContent })),
            error && make('p', { className: 'bad', textContent: errorText(error) }),
            buttons(running ? make('button', { textContent: T.hide, onclick: () => { hide(); close(); } })
                : make('button', { className: 'main', textContent: T.close, onclick: () => { localStorage.setItem(SEEN, job.id); close(); } }),
                error && setupLink(T.details)));
    }

    // After the page was loaded again, or in another browser
    async function resume() {
        const job = await ask().then((state) => state.job, () => null);
        if (job?.action !== 'update' || !job.running && localStorage.getItem(SEEN) === job.id) return false;
        follow(job);
        return true;
    }

    // One line of a dialog, from what docker/klipper/setup/versions.py says
    const part = (name, offer, installed) => ({ ...offer[name], now: installed[name], newest: offer[name].version });

    return { open, resume, isOpen, ask, part };
})();
