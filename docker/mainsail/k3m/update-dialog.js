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
            appTunnel: 'The connection to Klipper is closed for that, and opened again.'
        },
        test: 'This needs a test release of Rinkhals, which may have faults.',
        testAsk: 'I know that this is a test release',
        login: 'The server needs the login of the printer for that. Save it once on the page "Setup".',
        setup: 'To the page "Setup"', details: 'More on the page "Setup"',
        now: 'Update now', later: 'Later', skip: 'Skip this version', close: 'Close', hide: 'Hide',
        lost: 'The server does not answer right now, this goes on by itself …',
        steps: {
            connect: 'Connect and look around', rinkhals: 'Wait until Rinkhals has started', cable: 'Connect through the cable',
            copy: 'Copy the tunnel app', stop: 'Close the tunnel, GoKlipper takes over', files: 'Put the app in place',
            settings: 'Set the app', start: 'Open the tunnel', server: 'Set the server', klipper: 'Klipper connects to the printer'
        },
        errors: {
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
            appTunnel: 'Die Verbindung zu Klipper wird dafür geschlossen und danach wieder geöffnet.'
        },
        test: 'Das geht nur mit einem Test-Release von Rinkhals, das Fehler haben kann.',
        testAsk: 'Mir ist klar, dass das ein Test-Release ist',
        login: 'Dafür braucht der Server den Zugang zum Drucker. Speichere ihn einmal auf der Seite „Setup“.',
        setup: 'Zur Seite „Setup“', details: 'Mehr auf der Seite „Setup“',
        now: 'Jetzt aktualisieren', later: 'Später', skip: 'Diese Version überspringen', close: 'Schließen', hide: 'Ausblenden',
        lost: 'Der Server antwortet gerade nicht, es geht von selbst weiter …',
        steps: {
            connect: 'Verbinden und umsehen', rinkhals: 'Warten, bis Rinkhals gestartet ist', cable: 'Über das Kabel verbinden',
            copy: 'Tunnel-App kopieren', stop: 'Tunnel schließen, GoKlipper übernimmt', files: 'App einsetzen',
            settings: 'App einstellen', start: 'Tunnel öffnen', server: 'Server einstellen', klipper: 'Klipper verbindet sich mit dem Drucker'
        },
        errors: {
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
        const lines = [T.plan.check];
        if (parts.app) lines.push(`${T.plan.app} ${T.plan.appTunnel}`);
        return lines;
    }
    const warnings = () => [];

    // offer: { parts: { app, rinkhals, firmware: { now, newest, changes } }, test, saved, later, skip }
    function open(offer) {
        const { parts } = offer, names = Object.keys(T.parts).filter((name) => parts[name]);
        const rows = names.map((name) => make('tr', {}, make('td', { textContent: T.parts[name] }),
            make('td', {}, `${parts[name].now} → `, make('b', { textContent: parts[name].newest }))));
        const changes = names.filter((name) => parts[name].changes).map((name) => make('details', {},
            make('summary', { textContent: fill(T.changes, `${T.parts[name]} ${parts[name].newest}`) }),
            make('pre', { textContent: parts[name].changes })));
        const start = make('button', { className: 'main', textContent: T.now, disabled: Boolean(offer.test) });
        const known = offer.test && make('input', { type: 'checkbox', onchange: () => { start.disabled = !known.checked; } });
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
            start.disabled = false;
        };
        const button = (text, action) => action && make('button', { textContent: text, onclick: () => { close(); action(); } });
        show(make('h2', { textContent: T.title }), make('table', {}, ...rows), ...changes,
            make('h3', { textContent: T.order }), make('ol', {}, ...plan(parts).map((textContent) => make('li', { textContent }))),
            ...warnings(parts).map((textContent) => make('p', { className: 'warn', textContent })),
            offer.test && make('p', { className: 'warn' }, T.test, make('br'), make('label', {}, known, ' ', T.testAsk)),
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
                className: state(step), textContent: fill(T.steps[step.name] || step.name, step.detail)
            }))),
            ...notes.map((note) => make('p', { className: 'warn', textContent: errorText(note) })),
            running && lost && make('p', { className: 'warn', textContent: T.lost }),
            ...(running ? warnings({}, job) : []).map((textContent) => make('p', { className: 'warn', textContent })),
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

    return { open, resume, isOpen, ask };
})();
