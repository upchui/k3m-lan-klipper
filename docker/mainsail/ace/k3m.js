// Additions to ACEPRO's page: dryer presets, the switches of the ACE and of the filament
// backup, a dialog for the color of a spool, German texts and a hint while Klipper is not ready. Loaded before ace-dashboard.js, whose
// component it extends on its way into Vue.createApp. ace.html.patch has the HTML.

const EN = {
    switchOn: 'Switch the ACE on',
    switchOff: 'Switch the ACE off',
    isOff: 'The ACE is switched off: Klipper ignores tool changes and prints from the spool holder.',
    notReady: 'Klipper is not ready.',
    waiting: 'Waiting for the printer. Klipper connects by itself as soon as it is there.',
    humidity: 'Humidity',
    loaded: 'Loaded',
    loadedBadge: 'LOADED',
    targetBadge: 'NEXT',
    none: 'nothing',
    changing: 'Changing to T{tool}, not confirmed yet',
    rfidSync: 'Take material and color from the spool\'s tag. Untick it to change tagged spools by hand.',
    backup: 'Filament backup: when a spool runs out, go on with another one of the same material and color.',
    purge: 'Purge amount',
    purgeHint: '1 is what Anycubic\'s slicer calculates for each pair of colors. Less saves filament and time, more helps if the old color still shows. It counts from the next change on.',
    purgeTable: 'mm of filament per change',
    otherMaterial: 'Other…',
    materialName: 'Name of the material:',
    pickColor: 'Pick a color',
    lockedColor: 'This color comes from the spool\'s tag. Untick the box above the slots to change it.',
    colorOf: 'Color of slot {slot}',
    hue: 'Hue',
    colorBefore: 'Color until now',
    colorNew: 'New color',
    applyColor: 'Apply',
    presetStart: 'Dry with these values now',
    presetSave: '+ Preset',
    presetSaveHint: 'Keep the temperature and duration below as a preset',
    presetName: 'Name of the preset with {temp} °C and {time}:',
    presetDelete: 'Delete this preset'
};

const DE = {
    header: {
        title: 'ACE Pro',
        connectionLabel: 'Status',
        connected: 'Verbunden',
        disconnected: 'Getrennt',
        instance: 'Gerät:',
        instanceLabel: 'ACE {index}'
    },
    cards: {
        deviceStatus: 'Gerät',
        dryer: 'Trockner',
        slots: 'Filament',
        quickActions: 'Weitere Aktionen'
    },
    deviceInfo: {
        model: 'Modell',
        firmware: 'Firmware',
        bootFirmware: 'Bootloader',
        status: 'Status',
        temp: 'Temperatur',
        fan: 'Lüfter',
        usb: 'USB',
        rfid: 'RFID',
        rfidOn: 'An',
        rfidOff: 'Aus'
    },
    dryer: {
        status: 'Status',
        targetTemp: 'Zieltemperatur',
        duration: 'Dauer',
        remainingTime: 'Noch',
        currentTemperature: 'Temperatur',
        inputs: { temp: 'Temperatur (°C):', duration: 'Dauer (min):' },
        buttons: { start: 'Trocknen', stop: 'Stoppen' }
    },
    slots: {
        slot: 'Fach',
        status: 'Status',
        type: 'Material',
        temp: 'Düse °C',
        sku: 'Artikel',
        rfid: 'RFID'
    },
    quickActions: {
        unload: 'Angaben speichern',
        stopAssist: 'Nachschub überall aus',
        refresh: 'Neu laden'
    },
    buttons: {
        load: 'Laden',
        unload: 'Entladen',
        assistOn: 'Nachschub an',
        assistOff: 'Nachschub aus'
    },
    dialogs: {
        feedTitle: 'Filament vorschieben, Fach {slot}',
        retractTitle: 'Filament zurückziehen, Fach {slot}',
        length: 'Länge (mm):',
        speed: 'Geschwindigkeit (mm/s):',
        execute: 'Los',
        cancel: 'Abbrechen'
    },
    notifications: {
        websocketConnected: 'Verbunden',
        websocketDisconnected: 'Verbindung getrennt',
        apiError: 'Fehler: {error}',
        loadError: 'Status nicht lesbar: {error}',
        commandSuccess: '{command} ausgeführt',
        commandSent: '{command} gesendet',
        commandError: 'Fehler: {error}',
        commandErrorGeneric: 'Der Befehl ist fehlgeschlagen',
        executeError: 'Der Befehl ist fehlgeschlagen: {error}',
        feedAssistOn: 'Nachschub für Fach {index} an',
        feedAssistOff: 'Nachschub für Fach {index} aus',
        feedAssistAllOff: 'Nachschub für alle Fächer aus',
        feedAssistAllOffError: 'Der Nachschub lässt sich nicht ausschalten',
        refreshStatus: 'Neu geladen',
        validation: {
            tempRange: 'Die Temperatur muss zwischen 20 und 55 °C liegen',
            durationMin: 'Die Dauer muss mindestens 1 Minute sein',
            feedLength: 'Die Länge muss mindestens 1 mm sein',
            retractLength: 'Die Länge muss mindestens 1 mm sein'
        }
    },
    statusMap: { ready: 'Bereit', busy: 'Beschäftigt', unknown: 'Unbekannt', disconnected: 'Getrennt' },
    dryerStatusMap: { drying: 'Trocknet', stop: 'Aus' },
    connectionStateMap: {
        connected: 'Verbunden',
        reconnecting: 'Verbindet neu',
        connecting: 'Verbindet',
        initializing: 'Startet',
        disabled: 'Ausgeschaltet',
        disconnected: 'Getrennt',
        unknown: 'Unbekannt'
    },
    slotStatusMap: { ready: 'Bereit', empty: 'Leer', busy: 'Beschäftigt', unknown: 'Unbekannt' },
    rfidStatusMap: { 0: 'Kein Chip', 1: 'Fehler', 2: 'Erkannt', 3: 'Wird gelesen' },
    common: { unknown: 'Unbekannt' },
    time: { hours: ' h', minutes: 'min', minutesShort: ' min', secondsShort: ' s' },
    k3m: {
        switchOn: 'ACE einschalten',
        switchOff: 'ACE ausschalten',
        isOff: 'Der ACE ist ausgeschaltet: Klipper lässt Filamentwechsel aus und druckt von der Spule am Halter.',
        notReady: 'Klipper ist nicht bereit.',
        waiting: 'Warte auf den Drucker. Klipper verbindet sich von selbst, sobald er da ist.',
        humidity: 'Luftfeuchte',
        loaded: 'Geladen',
        loadedBadge: 'GELADEN',
        targetBadge: 'NÄCHSTES',
        none: 'nichts',
        changing: 'Wechselt zu T{tool}, noch nicht bestätigt',
        rfidSync: 'Material und Farbe vom Chip der Spule nehmen. Ohne Haken lassen sich auch Spulen mit Chip von Hand ändern.',
        backup: 'Filament-Backup: Ist eine Spule leer, mit einer anderen mit gleichem Material und gleicher Farbe weiterdrucken.',
        purge: 'Spülmenge',
        purgeHint: '1 ist, was Anycubics Slicer für jedes Farbpaar berechnet. Weniger spart Filament und Zeit, mehr hilft, wenn die alte Farbe noch zu sehen ist. Gilt ab dem nächsten Wechsel.',
        purgeTable: 'mm Filament pro Wechsel',
        otherMaterial: 'Anderes …',
        materialName: 'Name des Materials:',
        pickColor: 'Farbe aussuchen',
        lockedColor: 'Diese Farbe kommt vom Chip der Spule. Ohne den Haken über den Fächern lässt sie sich ändern.',
        colorOf: 'Farbe von Fach {slot}',
        hue: 'Farbton',
        colorBefore: 'Bisherige Farbe',
        colorNew: 'Neue Farbe',
        applyColor: 'Übernehmen',
        presetStart: 'Jetzt mit diesen Werten trocknen',
        presetSave: '+ Preset',
        presetSaveHint: 'Temperatur und Dauer von unten als Preset behalten',
        presetName: 'Name des Presets mit {temp} °C und {time}:',
        presetDelete: 'Dieses Preset löschen'
    }
};

// A start to work with, they can be changed on the page. ACEPRO's page takes 55 °C at most.
const PRESETS = [
    { name: 'PLA', temp: 45, minutes: 240 },
    { name: 'PETG', temp: 55, minutes: 360 },
    { name: 'TPU', temp: 50, minutes: 360 },
    { name: 'ABS / ASA', temp: 55, minutes: 240 },
    { name: 'PA', temp: 55, minutes: 720 }
];
// One click for what most spools have, roughly from light to dark and along the rainbow
const FILAMENT_COLORS = [
    '#ffffff', '#c8c8c8', '#7d7d7d', '#101010', '#e8d3b0', '#8b5a2b', '#d32027', '#f37021',
    '#f9d616', '#8cc63f', '#00843d', '#00a3b4', '#5bc2e7', '#0057b8', '#6a3fa0', '#f49ac1'
];
// Moonraker keeps them, so that every browser shows the same
const PRESETS_ITEM = { namespace: 'k3m_ace', key: 'dryer_presets' };

const methods = {
    async request(path, body) {
        const response = await fetch(this.apiBase + path, body && {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        });
        const answer = await response.json();
        if (answer.error) {
            throw new Error(answer.error.message || answer.error);
        }
        return answer.result;
    },

    async loadPrinter() {
        try {
            const info = await this.request('/printer/info');
            this.waiting = info.state === 'startup';
            if (this.waiting) {
                this.aceEnabled = null;
                this.hint = this.t('k3m.waiting');
                return;
            }
            if (info.state !== 'ready') {
                throw new Error(info.state_message);
            }
            const box = `ace_instance_${this.selectedInstance}`;
            const { status } = await this.request(`/printer/objects/query?print_stats&ace&color_purge&${box}=dryer_status,protocol`);
            this.printing = ['printing', 'paused'].includes(status.print_stats.state);
            this.aceEnabled = status.ace.ace_pro_enabled;
            this.backup = status.ace.endless_spool_enabled;
            this.purge = status.color_purge || {};
            this.boxName = status[box]?.protocol === 'ace2_proto' ? 'ACE 2 Pro' : 'ACE Pro';
            this.dryerSeconds = status[box]?.dryer_status?.remain_time || 0;
            this.hint = this.aceEnabled ? '' : this.t('k3m.isOff');
        } catch (error) {
            this.waiting = false;
            this.aceEnabled = null;
            this.hint = `${this.t('k3m.notReady')}\n${error.message}`;
        }
    },

    formatTime(minutes) {
        const [h, min] = [Math.floor(minutes / 60), minutes % 60];
        return [h && `${h} h`, (min || !h) && `${min} min`].filter(Boolean).join(' ');
    },

    async switchAce() {
        try {
            await this.request('/printer/gcode/script', { script: `SET_PIN PIN=ACE_Pro VALUE=${this.aceEnabled ? 0 : 1}` });
        } catch (error) {
            this.showNotification(this.t('notifications.commandError', { error: error.message }), 'error');
        }
        this.loadStatus();
    },

    async switchRfid(on) {
        await this.executeCommand(on ? 'ACE_ENABLE_RFID_SYNC' : 'ACE_DISABLE_RFID_SYNC');
    },

    async switchBackup(on) {
        await this.executeCommand(on ? 'ACE_ENABLE_ENDLESS_SPOOL' : 'ACE_DISABLE_ENDLESS_SPOOL');
    },

    async setPurge() {
        try {
            await this.request('/printer/gcode/script', { script: `SET_COLOR_PURGE MULTIPLIER=${this.purgeWish}` });
        } catch (error) {
            this.showNotification(this.t('notifications.commandError', { error: error.message }), 'error');
        }
        await this.loadPrinter();
        this.purgeWish = null;
    },

    colorOfTool(tool) {
        const slots = this.instancesPanels.flatMap(panel => panel.slots);
        return this.getColorHex(slots.find(slot => slot.tool === Number(tool))?.color);
    },

    // The dialog works with hue, saturation and value, and shows the hex code of it
    showColor(text, typing = false) {
        const rgb = this.hexToRgb(text);
        if (!rgb) {
            return;         // not yet typed to the end
        }
        const [r, g, b] = rgb.map(part => part / 255);
        const value = Math.max(r, g, b);
        const span = value - Math.min(r, g, b);
        if (span) {         // a gray has no hue, the last one stays
            const sixth = value === r ? (g - b) / span : value === g ? 2 + (b - r) / span : 4 + (r - g) / span;
            this.picker.hue = Math.round(sixth * 60 + 360) % 360;
        }
        this.picker.saturation = value && span / value;
        this.picker.value = value;
        this.picker.hex = `#${text.trim().replace('#', '').toLowerCase()}`;
        if (!typing) {
            this.picker.text = this.picker.hex;
        }
    },

    mixColor() {
        const { hue, saturation, value } = this.picker;
        const part = n => {
            const k = (n + hue / 60) % 6;
            return Math.round(255 * value * (1 - saturation * Math.max(0, Math.min(k, 4 - k, 1))));
        };
        this.picker.hex = this.picker.text = this.getColorHex([part(5), part(3), part(1)]);
    },

    pickShade(event) {
        if (!(event.buttons & 1)) {
            return;
        }
        const area = event.currentTarget;
        const { left, top, width, height } = area.getBoundingClientRect();
        const within = part => Math.max(0, Math.min(1, part));
        area.setPointerCapture(event.pointerId);        // goes on outside of the area
        this.picker.saturation = within((event.clientX - left) / width);
        this.picker.value = 1 - within((event.clientY - top) / height);
        this.mixColor();
    },

    async applyColor() {
        const { unit, index, hex } = this.picker;
        // What the slot is now: the dialog may have been open for long
        const slot = this.instancesPanels.find(panel => panel.index === unit)?.slots.find(one => one.index === index);
        this.picker = null;
        if (slot) {
            slot.hex = hex;
            await this.setSlotColor(index, unit, hex, slot.tool, slot.material || slot.type || '', slot.temp);
            this.loadStatus();
        }
    },

    async loadPresets() {
        try {
            const { namespace, key } = PRESETS_ITEM;
            this.dryerPresets = (await this.request(`/server/database/item?namespace=${namespace}&key=${key}`)).value;
        } catch (error) {
            // Nobody has changed them yet
        }
    },

    async storePresets(presets) {
        try {
            await this.request('/server/database/item', { ...PRESETS_ITEM, value: presets });
            this.dryerPresets = presets;
        } catch (error) {
            this.showNotification(this.t('notifications.commandError', { error: error.message }), 'error');
        }
    },

    savePreset() {
        const [temp, minutes] = [this.dryingTemp, this.dryingDuration];
        const name = (window.prompt(this.t('k3m.presetName', { temp, time: this.formatTime(minutes) })) || '').trim();
        if (name) {
            this.storePresets([...this.dryerPresets.filter(preset => preset.name !== name), { name, temp, minutes }]);
        }
    },

    deletePreset(index) {
        this.storePresets(this.dryerPresets.filter((_, i) => i !== index));
    },

    async dryWith(preset) {
        this.dryingTemp = preset.temp;
        this.dryingDuration = preset.minutes;
        if (this.dryerStatus.status === 'drying') {
            await this.stopDrying();
        }
        await this.startDrying();
    }
};

const createAppOfVue = Vue.createApp;
Vue.createApp = component => {
    const { data, mounted } = component;
    const { executeCommand, handleWebSocketMessage, loadStatus, setSlotMaterial } = component.methods;
    Object.assign(component.methods, methods, {
        async loadStatus() {
            await this.loadPrinter();
            // Without Klipper there is no answer, only an error message every few seconds
            if (this.aceEnabled !== null) {
                await loadStatus.call(this);
                // ACEPRO's page guesses whether it got seconds or minutes
                this.dryerStatus.remain_time = this.dryerSeconds / 60;
            }
        },
        // What was changed elsewhere, as on the printer's screen, shows at once and not only
        // with the next question. Klipper forgets who listens when it starts again
        subscribeToStatus() {
            const objects = { ace: null, color_purge: null };
            for (const index of [0, 1, 2, 3]) {     // what is not there is never reported
                objects[`ace_instance_${index}`] = ['connection_state', 'dryer_status', 'feed_assist_slot', 'rfid_sync_enabled', 'slots', 'status'];
            }
            this.ws.send(JSON.stringify({ jsonrpc: '2.0', method: 'printer.objects.subscribe', params: { objects }, id: 5434 }));
        },
        handleWebSocketMessage(data) {
            handleWebSocketMessage.call(this, data);
            if (data.method === 'notify_klippy_ready') {
                this.subscribeToStatus();
            }
            if (/^notify_(klippy|status_update)/.test(data.method) && !this.loadingSoon) {
                this.loadingSoon = setTimeout(() => {
                    this.loadingSoon = null;
                    this.loadStatus();
                }, 200);
            }
        },
        // Loading a spool takes minutes, and Klipper only answers when it is done
        executeCommand(command, params) {
            this.showNotification(this.t('notifications.commandSent', { command }));
            return executeCommand.call(this, command, params);
        },
        // ACEPRO's driver reports a spool that was read by its tag as true, not as 2
        isSlotLocked(unit, slot) {
            const panel = this.instancesPanels.find(p => p.index === unit.index);
            return !!(panel && panel.rfidSyncEnabled && this.isRfidIdentified(slot.rfid));
        },
        // Instead of the browser's own dialog, which is another one everywhere
        openColorPicker(unit, index, color, tool, material, temp, slot) {
            if (this.isSlotLocked({ index: unit }, slot)) {
                return;
            }
            const before = this.getColorHex(color);
            this.picker = { unit, index, before, hue: 0, saturation: 0, value: 0, hex: before, text: before };
            this.showColor(before);
            this.$nextTick(() => this.$refs.pickerText.select());
        },
        async setSlotMaterial(slot, unit, tool, material, ...rest) {
            const name = material === '?' ? (window.prompt(this.t('k3m.materialName')) || '').trim() : material;
            if (name) {
                await setSlotMaterial.call(this, slot, unit, tool, name, ...rest);
            }
            this.loadStatus();
        }
    });
    return createAppOfVue({
        ...component,
        data() {
            const values = data.call(this);
            values.translations.en.k3m = EN;
            values.translations.de = DE;
            values.materialOptions['PEBA 95A'] = 230;     // Anycubic has it, and a preset for it
            values.currentLanguage = navigator.language.startsWith('de') ? 'de' : 'en';
            return { ...values, dryerPresets: PRESETS, filamentColors: FILAMENT_COLORS, picker: null, boxName: '', aceEnabled: null, backup: false, purge: {}, purgeWish: null, dryerSeconds: 0, loadingSoon: null, printing: false, waiting: false, hint: '' };
        },
        mounted() {
            mounted.call(this);
            this.loadPresets();
        }
    });
};
