/* Админка: вход, сессии, программы, участники, коды станций, расписание --- */

(() => {
    "use strict";

    const DOD = window.DOD;
    if (!DOD) {
        return;
    }

    function confirmAction(message) {
        return window.confirm(message);
    }

    function reloadSoon(delay) {
        window.setTimeout(() => window.location.reload(), delay || 500);
    }

    /* Вход ----------------------------------------------------------------- */

    function setupLogin() {
        const form = document.getElementById("login-form");
        if (!form) {
            return;
        }
        const username = document.getElementById("login-username");
        const password = document.getElementById("login-password");
        const error = document.getElementById("login-error");
        const submit = document.getElementById("login-submit");

        form.addEventListener("submit", async event => {
            event.preventDefault();
            error.textContent = "";
            if (!username.value.trim() || !password.value) {
                error.textContent = "Введите логин и пароль.";
                return;
            }
            submit.disabled = true;
            submit.textContent = "Входим…";
            try {
                const user = await DOD.apiFetch("/api/admin/login", {
                    method: "POST",
                    json: {
                        username: username.value.trim(),
                        password: password.value
                    }
                });
                const nextUrl = window.DOD_LOGIN && window.DOD_LOGIN.nextUrl;
                window.location.href = nextUrl || user.landing || "/admin";
            } catch (err) {
                error.textContent = err.message;
                submit.disabled = false;
                submit.textContent = "Войти";
            }
        });
    }

    /* Дашборд -------------------------------------------------------------- */

    function setupDashboard() {
        document.querySelectorAll("[data-session-cleanup]").forEach(button => {
            button.addEventListener("click", async () => {
                const sessionId = button.dataset.sessionCleanup;
                if (!confirmAction("Архивировать участников с < 5 станций? Участники 5/5 сохранятся.")) {
                    return;
                }
                button.disabled = true;
                try {
                    const result = await DOD.apiFetch(
                        "/api/admin/sessions/" + sessionId + "/cleanup",
                        { method: "POST" }
                    );
                    DOD.toast("Архивировано участников: " + (result.archived || 0), "success");
                    reloadSoon();
                } catch (err) {
                    button.disabled = false;
                    DOD.toast(err.message, "error");
                }
            });
        });

        document.querySelectorAll("[data-session-delete]").forEach(button => {
            button.addEventListener("click", async () => {
                const sessionId = button.dataset.sessionDelete;
                if (!confirmAction("Удалить сессию и всех её участников? Это необратимо.")) {
                    return;
                }
                button.disabled = true;
                try {
                    await DOD.apiFetch("/api/admin/sessions/" + sessionId, {
                        method: "DELETE"
                    });
                    DOD.toast("Сессия удалена", "success");
                    reloadSoon();
                } catch (err) {
                    button.disabled = false;
                    DOD.toast(err.message, "error");
                }
            });
        });
    }

    /* Сессии --------------------------------------------------------------- */

    function setupSessions() {
        const modal = document.getElementById("session-modal");
        const form = document.getElementById("session-editor");
        if (!modal || !form) {
            return;
        }
        const idInput = document.getElementById("session-id");
        const dateInput = document.getElementById("session-date");
        const startInput = document.getElementById("session-start");
        const endInput = document.getElementById("session-end");
        const codeInput = document.getElementById("session-code-input");
        const error = document.getElementById("session-editor-error");
        const title = document.getElementById("session-modal-title");
        const save = document.getElementById("session-save");

        function openEditor() {
            error.textContent = "";
            save.disabled = false;
            save.textContent = "Сохранить";
            DOD.openModal(modal);
        }

        function resetForNew() {
            idInput.value = "";
            dateInput.value = "";
            startInput.value = "";
            endInput.value = "";
            codeInput.value = "";
            codeInput.disabled = false;
            title.textContent = "Новая сессия";
            openEditor();
        }

        document.querySelectorAll("[data-session-new]").forEach(button => {
            button.addEventListener("click", resetForNew);
        });

        document.querySelectorAll("[data-session-edit]").forEach(button => {
            button.addEventListener("click", () => {
                idInput.value = button.dataset.id;
                dateInput.value = button.dataset.date || "";
                startInput.value = button.dataset.starts || "";
                endInput.value = button.dataset.ends || "";
                codeInput.value = button.dataset.code || "";
                title.textContent = "Изменить сессию";
                openEditor();
            });
        });

        form.addEventListener("submit", async event => {
            event.preventDefault();
            error.textContent = "";
            if (!dateInput.value || !startInput.value || !endInput.value) {
                error.textContent = "Заполните дату, начало и окончание.";
                return;
            }
            const payload = {
                event_date: dateInput.value,
                starts_at: startInput.value,
                ends_at: endInput.value
            };
            const code = codeInput.value.trim().toUpperCase();
            if (code) {
                payload.session_code = code;
            } else if (!idInput.value) {
                payload.session_code = null;
            }

            save.disabled = true;
            save.textContent = "Сохраняем…";
            try {
                if (idInput.value) {
                    await DOD.apiFetch("/api/admin/sessions/" + idInput.value, {
                        method: "PATCH",
                        json: payload
                    });
                } else {
                    if (!payload.session_code) {
                        delete payload.session_code;
                    }
                    await DOD.apiFetch("/api/admin/sessions", {
                        method: "POST",
                        json: payload
                    });
                }
                DOD.closeModal(modal);
                DOD.toast("Сессия сохранена", "success");
                reloadSoon();
            } catch (err) {
                error.textContent = err.message;
                save.disabled = false;
                save.textContent = "Сохранить";
            }
        });

        // Кнопки удаления сессии обрабатываются в setupDashboard() для всех страниц.
    }

    /* Программы ------------------------------------------------------------ */

    function parseJsonAttribute(raw) {
        if (!raw) {
            return null;
        }
        try {
            return JSON.parse(raw);
        } catch (_error) {
            return null;
        }
    }

    function setupPrograms() {
        const modal = document.getElementById("program-modal");
        const form = document.getElementById("program-editor");
        if (!modal || !form) {
            return;
        }
        const fields = {
            id: document.getElementById("program-id"),
            direction: document.getElementById("program-direction"),
            code: document.getElementById("program-code"),
            title: document.getElementById("program-title"),
            qualification: document.getElementById("program-qualification"),
            professions: document.getElementById("program-professions"),
            cost: document.getElementById("program-cost"),
            sort: document.getElementById("program-sort"),
            active: document.getElementById("program-active"),
            after9Duration: document.getElementById("program-after9-duration"),
            after9Budget: document.getElementById("program-after9-budget"),
            after9Paid: document.getElementById("program-after9-paid"),
            after11Duration: document.getElementById("program-after11-duration"),
            after11Budget: document.getElementById("program-after11-budget"),
            after11Paid: document.getElementById("program-after11-paid")
        };
        const error = document.getElementById("program-editor-error");
        const title = document.getElementById("program-modal-title");
        const save = document.getElementById("program-save");

        function openEditor() {
            error.textContent = "";
            save.disabled = false;
            save.textContent = "Сохранить";
            DOD.openModal(modal);
        }

        function optionToNumber(input) {
            if (input.value === "" || input.value === null) {
                return null;
            }
            const value = Number(input.value);
            return Number.isFinite(value) ? value : null;
        }

        function buildOption(duration, budget, paid) {
            const durationValue = duration.value.trim();
            const budgetValue = optionToNumber(budget);
            const paidValue = optionToNumber(paid);
            if (!durationValue && budgetValue === null && paidValue === null) {
                return null;
            }
            const result = {};
            if (durationValue) {
                result.duration = durationValue;
            }
            if (budgetValue !== null) {
                result.budget = budgetValue;
            }
            if (paidValue !== null) {
                result.paid = paidValue;
            }
            return result;
        }

        function fillOption(prefix, option) {
            fields[prefix + "Duration"].value = option && option.duration ? option.duration : "";
            fields[prefix + "Budget"].value =
                option && option.budget !== null && option.budget !== undefined
                    ? option.budget
                    : "";
            fields[prefix + "Paid"].value =
                option && option.paid !== null && option.paid !== undefined
                    ? option.paid
                    : "";
        }

        document.querySelectorAll("[data-program-new]").forEach(button => {
            button.addEventListener("click", () => {
                fields.id.value = "";
                fields.direction.value = fields.direction.options[0].value;
                fields.code.value = "";
                fields.title.value = "";
                fields.qualification.value = "";
                fields.professions.value = "";
                fields.cost.value = "";
                fields.sort.value = "0";
                fields.active.value = "true";
                fillOption("after9", null);
                fillOption("after11", null);
                title.textContent = "Новая программа";
                openEditor();
            });
        });

        document.querySelectorAll("[data-program-edit]").forEach(button => {
            button.addEventListener("click", () => {
                fields.id.value = button.dataset.id;
                fields.direction.value = button.dataset.direction;
                fields.code.value = button.dataset.code || "";
                fields.title.value = button.dataset.title || "";
                fields.qualification.value = button.dataset.qualification || "";
                fields.professions.value = button.dataset.professions || "";
                fields.cost.value = button.dataset.cost || "";
                fields.sort.value = button.dataset.sort || "0";
                fillOption("after9", parseJsonAttribute(button.dataset.after9));
                fillOption("after11", parseJsonAttribute(button.dataset.after11));
                fields.active.value = button.dataset.active === "false" ? "false" : "true";
                title.textContent = "Изменить программу";
                openEditor();
            });
        });

        form.addEventListener("submit", async event => {
            event.preventDefault();
            error.textContent = "";
            if (!fields.code.value.trim() || !fields.title.value.trim() || !fields.qualification.value.trim()) {
                error.textContent = "Заполните код, название и квалификацию.";
                return;
            }
            const payload = {
                direction_code: fields.direction.value,
                program_code: fields.code.value.trim(),
                title: fields.title.value.trim(),
                qualification: fields.qualification.value.trim(),
                additional_professions: fields.professions.value.trim() || null,
                after_9: buildOption(fields.after9Duration, fields.after9Budget, fields.after9Paid),
                after_11: buildOption(fields.after11Duration, fields.after11Budget, fields.after11Paid),
                tuition_cost: optionToNumber(fields.cost),
                sort_order: optionToNumber(fields.sort) || 0,
                is_active: fields.active.value === "true"
            };
            save.disabled = true;
            save.textContent = "Сохраняем…";
            try {
                if (fields.id.value) {
                    await DOD.apiFetch("/api/admin/programs/" + fields.id.value, {
                        method: "PATCH",
                        json: payload
                    });
                } else {
                    await DOD.apiFetch("/api/admin/programs", {
                        method: "POST",
                        json: payload
                    });
                }
                DOD.closeModal(modal);
                DOD.toast("Программа сохранена", "success");
                reloadSoon();
            } catch (err) {
                error.textContent = err.message;
                save.disabled = false;
                save.textContent = "Сохранить";
            }
        });

        document.querySelectorAll("[data-program-delete]").forEach(button => {
            button.addEventListener("click", async () => {
                if (!confirmAction("Удалить программу?")) {
                    return;
                }
                button.disabled = true;
                try {
                    await DOD.apiFetch("/api/admin/programs/" + button.dataset.programDelete, {
                        method: "DELETE"
                    });
                    DOD.toast("Программа удалена", "success");
                    reloadSoon();
                } catch (err) {
                    button.disabled = false;
                    DOD.toast(err.message, "error");
                }
            });
        });
    }

    /* Участники ------------------------------------------------------------- */

    function setupParticipants() {
        document.querySelectorAll("[data-participant-reset]").forEach(button => {
            button.addEventListener("click", async () => {
                if (!confirmAction("Сбросить прогресс участника " + (button.dataset.ticket || "") + "?")) {
                    return;
                }
                button.disabled = true;
                try {
                    await DOD.apiFetch(
                        "/api/admin/participants/" + button.dataset.participantReset + "/reset",
                        { method: "POST" }
                    );
                    DOD.toast("Прогресс сброшен", "success");
                    reloadSoon();
                } catch (err) {
                    button.disabled = false;
                    DOD.toast(err.message, "error");
                }
            });
        });

        document.querySelectorAll("[data-participant-delete]").forEach(button => {
            button.addEventListener("click", async () => {
                if (!confirmAction("Удалить архивированного участника?")) {
                    return;
                }
                button.disabled = true;
                try {
                    await DOD.apiFetch("/api/admin/participants/" + button.dataset.participantDelete, {
                        method: "DELETE"
                    });
                    DOD.toast("Участник удалён", "success");
                    reloadSoon();
                } catch (err) {
                    button.disabled = false;
                    DOD.toast(err.message, "error");
                }
            });
        });

        document.querySelectorAll("[data-import-form]").forEach(form => {
            form.addEventListener("submit", async event => {
                event.preventDefault();
                const input = form.querySelector('input[type="file"]');
                if (!input || !input.files || !input.files.length) {
                    DOD.toast("Выберите файл Excel.", "error");
                    return;
                }
                const formData = new FormData();
                formData.append("file", input.files[0]);
                try {
                    const result = await DOD.apiFetch(form.getAttribute("action"), {
                        method: "POST",
                        body: formData
                    });
                    DOD.toast(
                        "Импорт: добавлено " + result.inserted +
                        ", пропущено " + result.skipped_conflicts +
                        ", некорректных " + result.invalid,
                        "success"
                    );
                    reloadSoon(900);
                } catch (err) {
                    DOD.toast(err.message, "error");
                }
            });
        });
    }

    /* Коды станций ---------------------------------------------------------- */

    function formatRemaining(seconds) {
        const safe = Math.max(0, seconds);
        const minutes = Math.floor(safe / 60);
        const secs = safe % 60;
        return String(minutes).padStart(2, "0") + ":" + String(secs).padStart(2, "0");
    }

    function setupStationCodes() {
        const form = document.getElementById("station-code-form");
        const grid = document.getElementById("active-codes-grid");
        const empty = document.getElementById("codes-empty");
        const count = document.getElementById("active-codes-count");
        const error = document.getElementById("station-code-error");
        const submit = document.getElementById("station-code-submit");

        function updateCount() {
            if (!count || !grid) {
                return;
            }
            count.textContent = String(grid.querySelectorAll(".code-card").length);
        }

        function updateTimers() {
            if (!grid) {
                return;
            }
            const now = Date.now();
            grid.querySelectorAll(".code-card").forEach(card => {
                const timer = card.querySelector("[data-timer]");
                if (!timer) {
                    return;
                }
                const expires = Date.parse(card.dataset.expires || "");
                if (Number.isNaN(expires)) {
                    timer.textContent = "—";
                    return;
                }
                const remaining = Math.floor((expires - now) / 1000);
                if (remaining <= 0) {
                    timer.textContent = "срок истёк";
                    timer.style.opacity = ".6";
                } else {
                    timer.textContent = "осталось " + formatRemaining(remaining);
                }
            });
        }

        function bindRevoke(button) {
            button.addEventListener("click", async () => {
                if (!confirmAction("Отозвать код? Участники больше не смогут его отсканировать.")) {
                    return;
                }
                button.disabled = true;
                try {
                    await DOD.apiFetch(
                        "/api/admin/station-codes/" + button.dataset.revoke + "/revoke",
                        { method: "POST" }
                    );
                    const card = button.closest(".code-card");
                    if (card) {
                        card.remove();
                    }
                    updateCount();
                    if (empty && grid && !grid.querySelector(".code-card")) {
                        empty.hidden = false;
                    }
                    DOD.toast("Код отозван", "success");
                } catch (err) {
                    button.disabled = false;
                    DOD.toast(err.message, "error");
                }
            });
        }

        if (grid) {
            grid.querySelectorAll("[data-revoke]").forEach(bindRevoke);
        }
        updateTimers();
        window.setInterval(updateTimers, 1000);

        if (!form) {
            return;
        }
        form.addEventListener("submit", async event => {
            event.preventDefault();
            error.textContent = "";
            const select = document.getElementById("station-select");
            const stationId = Number(select.value);
            if (!stationId) {
                error.textContent = "Выберите станцию.";
                return;
            }
            submit.disabled = true;
            submit.textContent = "Генерируем…";
            try {
                const item = await DOD.apiFetch("/api/admin/station-codes", {
                    method: "POST",
                    json: { station_id: stationId }
                });
                const card = document.createElement("article");
                card.className = "code-card";
                card.dataset.codeId = item.id;
                card.dataset.expires = item.expires_at;
                card.innerHTML =
                    '<img src="' + item.qr_url + '" alt="QR-код станции" width="132" height="132" loading="lazy">' +
                    '<div class="code-card__body">' +
                    '<span class="code-card__name"></span>' +
                    '<span class="code-card__code"></span>' +
                    '<span class="code-card__timer" data-timer>осталось —</span>' +
                    '<span class="code-card__meta"></span>' +
                    '<div class="code-card__actions">' +
                    '<a class="btn btn--sm btn--ghost" download>Скачать QR</a>' +
                    '<button class="btn btn--sm btn--danger" type="button">Отозвать</button>' +
                    '</div></div>';
                card.querySelector(".code-card__name").textContent = item.station_id + ". " + item.station_name;
                card.querySelector(".code-card__code").textContent = item.code;
                card.querySelector(".code-card__meta").textContent =
                    "Выдал: " + item.created_by + " · код действует " + (window.DOD_TTL_MINUTES || 30) + " мин";
                const downloadLink = card.querySelector("a");
                downloadLink.href = item.qr_url;
                downloadLink.download = "station-" + item.code + ".png";
                const revokeButton = card.querySelector("button");
                revokeButton.dataset.revoke = item.id;
                bindRevoke(revokeButton);
                if (grid) {
                    grid.prepend(card);
                }
                if (empty) {
                    empty.hidden = true;
                }
                updateCount();
                updateTimers();
                DOD.toast("Код выдан: " + item.code, "success");
            } catch (err) {
                error.textContent = err.message;
            } finally {
                submit.disabled = false;
                submit.textContent = "Сгенерировать QR и код";
            }
        });
    }

    /* Расписание ------------------------------------------------------------ */

    function setupSchedule() {
        const form = document.getElementById("schedule-upload-form");
        if (form) {
            const fileInput = document.getElementById("schedule-file");
            const fileName = document.getElementById("schedule-file-name");
            const error = document.getElementById("schedule-upload-error");
            const submit = document.getElementById("schedule-upload-submit");

            if (fileInput) {
                fileInput.addEventListener("change", () => {
                    const file = fileInput.files && fileInput.files[0];
                    fileName.textContent = file
                        ? file.name + " · " + (file.size / 1024 / 1024).toFixed(2) + " МБ"
                        : "Файл не выбран.";
                });
            }

            form.addEventListener("submit", async event => {
                event.preventDefault();
                error.textContent = "";
                const file = fileInput.files && fileInput.files[0];
                if (!file) {
                    error.textContent = "Выберите файл изображения.";
                    return;
                }
                if (!["image/png", "image/jpeg", "image/webp"].includes(file.type)) {
                    error.textContent = "Допустимы только PNG, JPG и WEBP.";
                    return;
                }
                const formData = new FormData();
                formData.append("file", file);
                submit.disabled = true;
                submit.textContent = "Загружаем…";
                try {
                    await DOD.apiFetch("/api/admin/schedule/upload", {
                        method: "POST",
                        body: formData
                    });
                    DOD.toast("Расписание обновлено. Старая картинка стала неактивной.", "success");
                    reloadSoon();
                } catch (err) {
                    error.textContent = err.message;
                    submit.disabled = false;
                    submit.textContent = "Загрузить и сделать активной";
                }
            });
        }

        document.querySelectorAll("[data-schedule-delete]").forEach(button => {
            button.addEventListener("click", async () => {
                if (!confirmAction("Удалить неактивную картинку расписания?")) {
                    return;
                }
                button.disabled = true;
                try {
                    await DOD.apiFetch("/api/admin/schedule/" + button.dataset.scheduleDelete, {
                        method: "DELETE"
                    });
                    DOD.toast("Картинка удалена", "success");
                    reloadSoon();
                } catch (err) {
                    button.disabled = false;
                    DOD.toast(err.message, "error");
                }
            });
        });
    }

    document.addEventListener("DOMContentLoaded", () => {
        setupLogin();
        setupDashboard();
        setupSessions();
        setupPrograms();
        setupParticipants();
        setupStationCodes();
        setupSchedule();
    });
})();
