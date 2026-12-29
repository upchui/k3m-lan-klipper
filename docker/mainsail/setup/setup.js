// The page "Setup": puts the tunnel app on the printer over SSH and takes it off again.
// The work is done by docker/klipper/setup, this only asks and shows.

const EN = {
    title: 'Set up the printer',
    untested: 'Tested on one real Kobra 3 Max with an ACE Pro so far, the Kobra 3 Max V2 and the ACE 2 Pro only in emulation. For the first time, go through docs/first-start.md and stay next to the printer, with a hand on its power switch.',
    connect: 'Connect',
    connectText: 'The printer needs Rinkhals, an open SSH access and a network cable. "Check" only looks and changes nothing.',
    host: 'Address of the printer',
    user: 'User',
    password: 'Password',
    port: 'SSH port',
    passwordNote: 'Leave the password empty to use the saved one, or without one "rockchip", the default with Rinkhals. If you have changed it, enter yours. It is only kept if you press "Save".',
    saved: 'saved',
    save: 'Save',
    saveNote: '"Save" tries this login once and then keeps it on the server, the password in plain text. The server then looks every 6 hours whether there are updates for the printer.',
    savedNote: 'Saved: {}. The password is in plain text on the server and is never shown. "Forget" deletes it.',
    check: 'Check the printer',
    forget: 'Forget the printer here',
    forgetAsk: 'The server deletes the saved login and will no longer connect to this printer. The app stays on the printer. Go on?',
    updates: 'Updates',
    look: 'Check now',
    looking: 'Checking …',
    lookNote: 'Nothing is installed by itself. While something prints, the server does not log in.',
    checkedAt: 'Last seen: {}.',
    upToDate: 'Everything is up to date.',
    halted: 'The server does not log in any more, until you save the login again.',
    later: 'The last check did not work, the server tries again later.',
    noLists: 'The lists of the newest versions cannot be read right now. Is the server connected to the internet?',
    noV2: 'There is no release of Rinkhals for the Kobra 3 Max V2 yet, so there are no updates for it here.',
    blocked: 'There is a new firmware, {}. Do not update yet: no release of Rinkhals fits both your firmware and the new one. Without Rinkhals the printer would have no SSH and no tunnel.',
    offerFirmware: 'Firmware {}', offerRinkhals: 'Rinkhals {}', offerApp: 'Tunnel app {}',
    offerFrom: 'Installed: {}',
    offerBoth: 'Rinkhals {} goes first, because yours does not know the new firmware.',
    offerTest: 'This only works with a test release of Rinkhals, which may have faults.',
    offerSettings: 'All settings stay.',
    skipped: 'You have skipped this version, so Mainsail does not ask.',
    updateNow: 'Update now', updateTest: 'Install the test',
    changes: 'What is new in {}',
    found: 'Your printer',
    settings: 'Settings',
    address: 'Address of the cable',
    install: 'Install',
    update: 'Install again with these settings',
    installAsk: 'The printer\'s own software (GoKlipper) will be stopped, and Klipper on this server takes over. Is the printer idle, and are you next to it?',
    remove: 'Uninstall',
    removeAsk: 'The app is removed from the printer, and the printer\'s own software takes over again. The server keeps your print files and your config. Go on?',
    newKey: 'Accept the new key',
    noPrinter: 'No printer set up',
    waiting: 'Waiting for {}',
    ready: 'Connected to {}',
    printing: '{} is printing',
    notReady: '{}: Klipper is not ready',
    noAnswer: 'The server does not answer: {}',
    starting: 'Klipper on the server is not there, or is still starting.',
    notAllowed: 'This device may not do that. Add its network to TRUSTED_CLIENTS in .env.',
    facts: { model: 'Model', firmware: 'Firmware', rinkhals: 'Rinkhals', wired: 'Address of the cable', server: 'Address of this server', app: 'Tunnel app', print_state: 'Now' },
    appStates: { none: 'not installed (this server has version {})', on: '{}, tunnel is on', off: '{}, tunnel is off' },
    printStates: { standby: 'idle', printing: 'prints', paused: 'print paused', complete: 'idle', cancelled: 'idle', error: 'idle' },
    options: {
        start: ['Start the tunnel now', 'Klipper on this server takes over right after the installation.'],
        autostart: ['Start the tunnel whenever the printer is switched on', 'Leave this off until you trust it: then a power cycle always brings back the printer\'s own software.'],
        screen: ['The printer\'s screen shows and controls this Klipper', 'Anycubic\'s program stays as it is and gets its answers from here.'],
        ace: ['Look for an ACE Pro or ACE 2 Pro', 'One or two are found by themselves, also when you plug them in later. Both kinds do not work together. Without one, prints use the spool holder.'],
        spools: ['Use the spools that are set on the printer', 'They replace the ones stored on this server. The ACE reads spools with a chip by itself. What is missing then can be set on the page "ACE Pro".'],
        pid: ['Use this printer\'s own values for its heaters (PID)', 'The ones in the config come from someone else\'s printer. A copy of the old config is kept.']
    },
    slot: 'Slot {}',
    heaters: { extruder: 'Nozzle', heater_bed: 'Bed' },
    pidLine: '{name}: {printer} instead of {server}',
    versions: { rinkhals: 'This was tested with Rinkhals {}. Yours is another version.', firmware: 'This was tested with firmware {}. Yours is another version.' },
    actions: { check: 'Checking', save: 'Saving', update: 'Update', install: 'Installation', remove: 'Uninstalling', forget: 'Forgetting' },
    steps: {
        connect: 'Connect and look around', save: 'Save the login', rinkhals: 'Wait until Rinkhals has started', cable: 'Connect through the cable', copy: 'Copy the app', stop: 'Close the tunnel, GoKlipper takes over',
        files: 'Put the app in place', settings: 'Set the app', start: 'Stop GoKlipper and open the tunnel', server: 'Set the server',
        klipper: 'Klipper connects to the printer', spools: 'Set the spools', goklipper: 'Check GoKlipper', delete: 'Remove the app'
    },
    finished: {
        install: 'Done. The first time, go on with step 2 of docs/first-start.md before you heat or move anything.',
        save: 'Done. The login is saved.',
        remove: 'Done. The printer is as it was before the installation.',
        forget: 'Done. The server does not connect to a printer any more.'
    },
    notes: { spools: 'The spools could not be set: {}', goklipper: 'GoKlipper does not answer. Switch the printer off and on at its power switch, do not reboot it by software.' },
    problems: {
        model: 'This is only for the Kobra 3 Max and the Kobra 3 Max V2. Anycubic\'s settings on this printer say: {}', missing: 'A program is missing on the printer: {}',
        no_device: 'The printer has no serial port {}.', port_user: 'Another program uses the printer\'s controllers: {}. Switch off other Klipper apps in Rinkhals.',
        no_wired: 'The printer has no network cable, or no address on it. The tunnel does not work over Wi-Fi.',
        same_network: '{} is in the same network as the cable. Switch Wi-Fi off on the printer, and connect with the address of the cable.',
        space: 'The printer has too little free space ({} kB).', printing: 'The printer is printing. Wait until it is done.'
    },
    errors: {
        password: 'The printer does not accept this user and password.', default_password: 'The printer does not accept "rockchip", the default password of Rinkhals. Enter the one of your printer.', refused: 'The printer does not offer SSH there. Is Rinkhals running?',
        unreachable: 'The printer does not answer at this address.\n{}', hostkey: 'The printer identifies itself with another key than before. That is normal after Rinkhals was installed anew. Otherwise another device may have this address.',
        ssh: 'SSH does not work: {}', timeout: 'The printer takes too long to answer.', no_rinkhals: 'There is no Rinkhals on this device.',
        problems: 'That does not work yet, see below.', address: 'This is not an address of the printer\'s cable: {}', several_wired: 'The printer has several wired addresses. Choose one below: {}',
        server_address: 'The printer does not say which address this server has. ({})', copy: 'The files do not get onto the printer.', stop: 'The tunnel cannot be closed.',
        start: 'The tunnel did not start.\n{}', delete: 'The app cannot be deleted.', script: 'The printer stopped in the middle of it ({}).',
        klipper: 'The tunnel is open, but Klipper is not ready: {}\nLook at the message in Mainsail. If it does not change, switch the printer off and on, then install again.',
        print_unknown: 'The printer does not say whether it is printing. "Check now" logs in anyway.', no_login: 'No login is saved.',
        printing: 'A print is running. Wait until it is done.', busy: 'Something else is still running.', host: 'This is not an address: enter the one of the printer.',
        user: 'This is not a user name.', port: 'The port has to be between 1 and 65535.', internal: 'Something unexpected happened: {}'
    }
};

const DE = {
    title: 'Drucker einrichten',
    untested: 'Bisher an einem echten Kobra 3 Max mit ACE Pro getestet, der Kobra 3 Max V2 und der ACE 2 Pro nur in der Emulation. Geh beim ersten Mal docs/first-start.md durch und bleib neben dem Drucker, mit der Hand am Netzschalter.',
    connect: 'Verbinden',
    connectText: 'Der Drucker braucht Rinkhals mit SSH und ein Netzwerkkabel. „Prüfen“ sieht nur nach und ändert nichts.',
    host: 'Adresse des Druckers',
    user: 'Benutzer',
    password: 'Passwort',
    port: 'SSH-Port',
    passwordNote: 'Lass das Passwort leer, dann wird das gespeicherte benutzt, und ohne ein gespeichertes „rockchip“, der Standard von Rinkhals. Hast du es geändert, trag deins ein. Behalten wird es nur, wenn du auf „Speichern“ klickst.',
    saved: 'gespeichert',
    save: 'Speichern',
    saveNote: '„Speichern“ probiert diesen Zugang einmal aus und legt ihn dann auf dem Server ab, das Passwort im Klartext. Der Server sieht dann alle 6 Stunden nach, ob es Updates für den Drucker gibt.',
    savedNote: 'Gespeichert: {}. Das Passwort liegt im Klartext auf dem Server und wird nie angezeigt. „Vergessen“ löscht es.',
    check: 'Drucker prüfen',
    forget: 'Drucker hier vergessen',
    forgetAsk: 'Der Server löscht den gespeicherten Zugang und verbindet sich nicht mehr mit diesem Drucker. Die App bleibt auf dem Drucker. Weiter?',
    updates: 'Updates',
    look: 'Jetzt prüfen',
    looking: 'Prüft …',
    lookNote: 'Von selbst wird nichts installiert. Solange etwas druckt, meldet sich der Server nicht am Drucker an.',
    checkedAt: 'Zuletzt nachgesehen: {}.',
    upToDate: 'Alles ist aktuell.',
    halted: 'Der Server meldet sich nicht mehr an, bis du den Zugang neu speicherst.',
    later: 'Die letzte Prüfung ging nicht, der Server versucht es später noch einmal.',
    noLists: 'Die Listen der neuesten Versionen sind gerade nicht lesbar. Hat der Server Internet?',
    noV2: 'Für den Kobra 3 Max V2 gibt es noch kein Release von Rinkhals, deshalb gibt es hier keine Updates für ihn.',
    blocked: 'Es gibt eine neue Firmware, {}. Aktualisiere noch nicht: Kein Release von Rinkhals passt zu deiner und zur neuen Firmware. Ohne Rinkhals hätte der Drucker kein SSH und keinen Tunnel.',
    offerFirmware: 'Firmware {}', offerRinkhals: 'Rinkhals {}', offerApp: 'Tunnel-App {}',
    offerFrom: 'Installiert: {}',
    offerBoth: 'Rinkhals {} kommt zuerst dran, weil deins die neue Firmware nicht kennt.',
    offerTest: 'Das geht nur mit einem Test-Release von Rinkhals, das Fehler haben kann.',
    offerSettings: 'Alle Einstellungen bleiben.',
    skipped: 'Du hast diese Version übersprungen, deshalb fragt Mainsail nicht danach.',
    updateNow: 'Jetzt aktualisieren', updateTest: 'Test installieren',
    changes: 'Was ist neu in {}',
    found: 'Dein Drucker',
    settings: 'Einstellungen',
    address: 'Adresse des Kabels',
    install: 'Installieren',
    update: 'Mit diesen Einstellungen neu installieren',
    installAsk: 'Die eigene Software des Druckers (GoKlipper) wird angehalten, und Klipper auf diesem Server übernimmt. Druckt der Drucker gerade nichts, und stehst du daneben?',
    remove: 'Deinstallieren',
    removeAsk: 'Die App wird vom Drucker entfernt, und seine eigene Software übernimmt wieder. Druckdateien und Konfiguration auf dem Server bleiben. Weiter?',
    newKey: 'Neuen Schlüssel annehmen',
    noPrinter: 'Kein Drucker eingerichtet',
    waiting: 'Warte auf {}',
    ready: 'Verbunden mit {}',
    printing: '{} druckt',
    notReady: '{}: Klipper ist nicht bereit',
    noAnswer: 'Der Server antwortet nicht: {}',
    starting: 'Klipper auf dem Server ist nicht da oder startet noch.',
    notAllowed: 'Dieses Gerät darf das nicht. Trag sein Netz in .env bei TRUSTED_CLIENTS ein.',
    facts: { model: 'Modell', firmware: 'Firmware', rinkhals: 'Rinkhals', wired: 'Adresse des Kabels', server: 'Adresse dieses Servers', app: 'Tunnel-App', print_state: 'Gerade' },
    appStates: { none: 'nicht installiert (dieser Server hat Version {})', on: '{}, Tunnel ist an', off: '{}, Tunnel ist aus' },
    printStates: { standby: 'frei', printing: 'druckt', paused: 'Druck pausiert', complete: 'frei', cancelled: 'frei', error: 'frei' },
    options: {
        start: ['Tunnel gleich starten', 'Klipper auf diesem Server übernimmt direkt nach der Installation.'],
        autostart: ['Tunnel bei jedem Einschalten des Druckers starten', 'Lass das aus, bis du der Sache vertraust: Dann bringt Aus- und Einschalten immer die eigene Software des Druckers zurück.'],
        screen: ['Der Bildschirm des Druckers zeigt und steuert dieses Klipper', 'Anycubics Programm bleibt, wie es ist, und bekommt seine Antworten von hier.'],
        ace: ['Nach ACE Pro oder ACE 2 Pro suchen', 'Einer oder zwei werden von selbst erkannt, auch wenn du sie später einsteckst. Beide Arten zusammen gehen nicht. Ohne ACE druckt der Drucker von der Spulenhalterung.'],
        spools: ['Die am Drucker eingestellten Spulen übernehmen', 'Sie ersetzen die auf diesem Server gespeicherten. Spulen mit Chip liest der ACE selbst. Was dann noch fehlt, stellst du auf der Seite „ACE Pro“ ein.'],
        pid: ['Die Heizwerte dieses Druckers übernehmen (PID)', 'Die in der Konfiguration stammen von einem fremden Drucker. Von der alten Konfiguration bleibt eine Kopie.']
    },
    slot: 'Platz {}',
    heaters: { extruder: 'Düse', heater_bed: 'Bett' },
    pidLine: '{name}: {printer} statt {server}',
    versions: { rinkhals: 'Getestet wurde mit Rinkhals {}. Deins hat eine andere Version.', firmware: 'Getestet wurde mit Firmware {}. Deine hat eine andere Version.' },
    actions: { check: 'Prüfung', save: 'Speichern', update: 'Update', install: 'Installation', remove: 'Deinstallation', forget: 'Vergessen' },
    steps: {
        connect: 'Verbinden und umsehen', save: 'Zugang speichern', rinkhals: 'Warten, bis Rinkhals gestartet ist', cable: 'Über das Kabel verbinden', copy: 'App kopieren', stop: 'Tunnel schließen, GoKlipper übernimmt',
        files: 'App einsetzen', settings: 'App einstellen', start: 'GoKlipper anhalten und Tunnel öffnen', server: 'Server einstellen',
        klipper: 'Klipper verbindet sich mit dem Drucker', spools: 'Spulen eintragen', goklipper: 'GoKlipper prüfen', delete: 'App entfernen'
    },
    finished: {
        install: 'Fertig. Mach beim ersten Mal mit Schritt 2 aus docs/first-start.md weiter, bevor du etwas heizt oder bewegst.',
        save: 'Fertig. Der Zugang ist gespeichert.',
        remove: 'Fertig. Der Drucker ist wieder wie vor der Installation.',
        forget: 'Fertig. Der Server verbindet sich mit keinem Drucker mehr.'
    },
    notes: { spools: 'Die Spulen ließen sich nicht eintragen: {}', goklipper: 'GoKlipper antwortet nicht. Schalte den Drucker am Netzschalter aus und wieder ein, starte ihn nicht per Software neu.' },
    problems: {
        model: 'Das hier ist nur für den Kobra 3 Max und den Kobra 3 Max V2. In Anycubics Einstellungen auf diesem Drucker steht: {}', missing: 'Auf dem Drucker fehlt ein Programm: {}',
        no_device: 'Der Drucker hat keinen seriellen Anschluss {}.', port_user: 'Ein anderes Programm benutzt die Steuerungen des Druckers: {}. Schalte andere Klipper-Apps in Rinkhals aus.',
        no_wired: 'Der Drucker hat kein Netzwerkkabel oder darüber keine Adresse. Über WLAN funktioniert der Tunnel nicht.',
        same_network: '{} ist im selben Netz wie das Kabel. Schalte am Drucker das WLAN aus und verbinde dich mit der Adresse des Kabels.',
        space: 'Auf dem Drucker ist zu wenig Platz frei ({} kB).', printing: 'Der Drucker druckt gerade. Warte, bis er fertig ist.'
    },
    errors: {
        password: 'Der Drucker nimmt diesen Benutzer mit diesem Passwort nicht an.', default_password: 'Der Drucker nimmt „rockchip“ nicht an, das Standardpasswort von Rinkhals. Trag das deines Druckers ein.', refused: 'Der Drucker bietet dort kein SSH an. Läuft Rinkhals?',
        unreachable: 'Unter dieser Adresse antwortet kein Drucker.\n{}', hostkey: 'Der Drucker weist sich mit einem anderen Schlüssel aus als bisher. Das ist normal, wenn Rinkhals neu installiert wurde. Sonst hat vielleicht ein anderes Gerät diese Adresse.',
        ssh: 'SSH funktioniert nicht: {}', timeout: 'Der Drucker braucht zu lange für seine Antwort.', no_rinkhals: 'Auf diesem Gerät ist kein Rinkhals.',
        problems: 'So geht es noch nicht, siehe unten.', address: 'Das ist keine Adresse des Kabels am Drucker: {}', several_wired: 'Der Drucker hat mehrere Adressen am Kabel. Wähl unten eine aus: {}',
        server_address: 'Der Drucker sagt nicht, welche Adresse dieser Server hat. ({})', copy: 'Die Dateien kommen nicht auf den Drucker.', stop: 'Der Tunnel lässt sich nicht schließen.',
        start: 'Der Tunnel ist nicht gestartet.\n{}', delete: 'Die App lässt sich nicht löschen.', script: 'Der Drucker hat mittendrin aufgehört ({}).',
        klipper: 'Der Tunnel ist offen, aber Klipper ist nicht bereit: {}\nSieh dir die Meldung in Mainsail an. Bleibt sie, schalte den Drucker aus und ein und installiere noch einmal.',
        print_unknown: 'Der Drucker sagt nicht, ob er gerade druckt. „Jetzt prüfen“ meldet sich trotzdem an.', no_login: 'Es ist kein Zugang gespeichert.',
        printing: 'Es läuft ein Druck. Warte, bis er fertig ist.', busy: 'Es läuft noch etwas anderes.', host: 'Das ist keine Adresse: Trag die des Druckers ein.',
        user: 'Das ist kein Benutzername.', port: 'Der Port muss zwischen 1 und 65535 liegen.', internal: 'Etwas Unerwartetes ist passiert: {}'
    }
};

Vue.createApp({
    data: () => ({
        t: navigator.language.startsWith('de') ? DE : EN,
        host: '', user: 'root', password: '', port: 22,
        settings: {}, version: '', model: '', problem: '', klipper: {}, job: null, info: null, failure: '', sending: false,
        login: null, updates: {},
        options: { address: '', start: true, autostart: false, screen: true, ace: false, spools: false, pid: false }
    }),

    computed: {
        busy() { return this.sending || Boolean(this.job?.running || this.klipper.printing); },
        ready() { return Boolean(this.settings.PRINTER_IP) && this.klipper.state === 'ready'; },
        status() {
            const printer = this.settings.PRINTER_IP;
            const text = !printer ? this.t.noPrinter : this.klipper.printing ? this.t.printing
                : this.ready ? this.t.ready : this.klipper.state === 'startup' ? this.t.waiting : this.t.notReady;
            return text.replace('{}', printer) + (printer && this.model ? ` (${this.model})` : '');
        },
        facts() {
            const { info, t } = this;
            const app = t.appStates[!info.app ? 'none' : info.tunnel === 'started' ? 'on' : 'off'];
            // The printer has more words for it while it prepares a print
            const state = t.printStates[info.print_state]
                || info.print_state && `${t.printStates.printing} (${info.print_state})`;
            const values = {
                ...info, model: info.model_name, wired: info.wired.join(', '),
                app: app.replace('{}', info.app || this.version), print_state: state
            };
            return Object.entries(t.facts).map(([name, title]) => [title, values[name]]).filter(([, value]) => value);
        },
        isSaved() {
            const { login, host, user, port } = this;
            return Boolean(login) && login.host === host && login.user === user && login.port === port;
        },
        halted() { return ['password', 'default_password', 'hostkey'].includes(this.updates.error?.code); },
        checkedAt() {
            return this.updates.checked ? this.t.checkedAt.replace('{}', new Date(this.updates.checked * 1000).toLocaleString()) : '';
        },
        installed() {
            const { model_name: model, firmware, rinkhals, app } = this.updates.installed, { t } = this;
            const values = { model, firmware, rinkhals, app: app || t.appStates.none.replace('{}', this.version) };
            return Object.entries(values).map(([name, value]) => [t.facts[name], value]).filter(([, value]) => value);
        },
        appIsOld() {
            const { now, newest } = this.updates.app;
            return Boolean(now) && now.localeCompare(newest, undefined, { numeric: true }) < 0;
        },
        upToDate() {
            const { stable, test, blocked } = this.updates.offers;
            return !stable && !test && !blocked && !this.appIsOld && !this.updates.lists_error
                && this.updates.installed.model === 'K3M';
        },
        // In the order in which they would be installed
        offers() {
            const { t, updates: { installed, offers, app } } = this;
            const list = [];
            if (this.appIsOld) {
                list.push({
                    title: t.offerApp.replace('{}', app.newest), lines: [t.offerFrom.replace('{}', app.now), t.offerSettings],
                    skipped: this.updates.skipped.app === app.newest, parts: { app }
                });
            }
            for (const [kind, offer] of Object.entries({ stable: offers.stable, test: offers.test })) {
                if (!offer) continue;
                const { firmware, rinkhals } = offer, parts = [];
                if (firmware) parts.push([t.offerFirmware, 'firmware', firmware]);
                if (rinkhals) parts.push([t.offerRinkhals, 'rinkhals', rinkhals]);
                const lines = [t.offerFrom.replace('{}', parts.map(([title, name]) => title.replace('{}', installed[name])).join(', '))];
                if (kind === 'test') lines.push(t.offerTest);
                if (firmware && rinkhals) lines.push(t.offerBoth.replace('{}', rinkhals.version));
                const names = parts.map(([, name]) => name);
                list.push({
                    skipped: this.updates.skipped.printer === parts.map(([, , { version }]) => version).reverse().join(' '),
                    parts: names.every((name) => this.updates.parts.includes(name))
                        && Object.fromEntries(names.map((name) => [name, window.k3mUpdate.part(name, offer, installed)])),
                    title: parts.map(([title, , { version }]) => title.replace('{}', version)).join(' + '), test: kind === 'test', lines,
                    changes: parts.filter(([, , { changes }]) => changes).map(([title, , { version, changes }]) =>
                        [t.changes.replace('{}', title.replace('{}', version)), changes])
                });
            }
            return list;
        },
        pid() {
            return Object.entries(this.info.pid).filter(([, { printer, server }]) => `${printer}` !== `${server}`)
                .map(([name, { printer, server }]) => this.t.pidLine.replace('{name}', this.t.heaters[name])
                    .replace('{printer}', printer.join(' / ')).replace('{server}', server.join(' / ')));
        }
    },

    methods: {
        text(texts, { code, detail }) {
            return (texts[code] || code).replace('{}', detail).trim();
        },
        stepState(step, i) {
            return step.done ? 'done' : this.job.running ? 'now' : 'failed';
        },

        async request(body) {
            const response = await fetch('/server/k3m/setup', body && {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body)
            });
            if (response.status === 401 || response.status === 503) {
                throw new Error(response.status === 401 ? this.t.notAllowed : this.t.starting);
            }
            const answer = await response.json().catch(() => ({ error: { message: response.status } }));
            if (answer.error) {
                throw new Error(this.t.noAnswer.replace('{}', answer.error.message));
            }
            if (answer.result.error) {
                throw new Error(this.text(this.t.errors, answer.result.error));
            }
            return answer.result;
        },

        async load() {
            const state = await this.request();
            const before = this.job;
            Object.assign(this, state);
            if (!before && state.login && !this.host) {
                Object.assign(this, state.login);
            }
            this.host ||= state.settings.PRINTER_IP;
            if (this.job?.info && !this.job.running && (before?.running || !this.info)) {
                this.show(this.job);
            }
        },

        // What the job has found, and the settings that fit to it
        show(job) {
            // After an installation or its removal this is no longer true
            const info = this.info = job.action === 'check' || job.error ? job.info : null;
            if (info && job.action === 'check') {
                this.options = {
                    address: info.wired.includes(info.reached) ? info.reached : info.wired[0] || '',
                    start: true, autostart: info.enabled === '1',
                    screen: this.settings.SCREEN !== '0', ace: this.settings.ACE_TUNNEL !== '0',
                    // The stored ones belong to another printer, or there are none yet
                    spools: ![this.host, ...info.wired].includes(this.settings.PRINTER_IP),
                    pid: info.pid_foreign
                };
            }
        },

        async ask(action, newKey = false) {
            this.sending = true;
            this.failure = '';
            if (action === 'check') {
                this.info = null;
            }
            try {
                const { host, user, password, port, options } = this;
                Object.assign(this, await this.request(['forget', 'look'].includes(action) ? { action }
                    : { action, host, user, password, port, options, new_key: newKey }));
            } catch (error) {
                this.failure = error.message;
            }
            this.sending = false;
        },
        update({ parts, test }) {
            window.k3mUpdate.open({ parts, test, saved: true });
        },
        install() {
            if (!this.options.start || confirm(this.t.installAsk)) {
                this.ask('install');
            }
        },
        remove() {
            if (confirm(this.t.removeAsk)) {
                this.ask('remove');
            }
        },
        forget() {
            if (confirm(this.t.forgetAsk)) {
                this.ask('forget');
            }
        },

        async keepLoading() {
            for (let lost = false; ; await new Promise((done) => setTimeout(done, this.job?.running || this.updates.looking ? 700 : 4000))) {
                try {
                    await this.load();
                    if (lost) {
                        this.failure = '';
                    }
                    lost = false;
                } catch (error) {
                    this.failure = error.message;
                    lost = true;
                }
            }
        }
    },

    mounted() {
        document.documentElement.lang = this.t === DE ? 'de' : 'en';
        document.title = this.t.title;
        this.keepLoading();
        window.k3mUpdate.resume();
    }
}).mount('#app');
