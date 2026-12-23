/* Общие функции сайта и главная страница ---------------------------------- */

(() => {
    "use strict";

    const KEYS = {
        participant: "dod_participant_id",
        ticket: "dod_ticket_code",
        session: "dod_session_code",
        flash: "dod_flash"
    };

    function storageGet(key, storage) {
        try {
            return (storage || localStorage).getItem(key);
        } catch (_error) {
            return null;
        }
    }

    function storageSet(key, value, storage) {
        try {
            (storage || localStorage).setItem(key, value);
        } catch (_error) {
            // приватный режим / storage отключён
        }
    }

    function storageRemove(key, storage) {
        try {
            (storage || localStorage).removeItem(key);
        } catch (_error) {
            // ignore
        }
    }

    function toast(message, type) {
        const container = document.getElementById("toast-container");
        if (!container) {
            return;
        }
        const node = document.createElement("div");
        node.className = "toast" + (type ? " toast--" + type : "");
        node.textContent = message;
        container.appendChild(node);
        window.setTimeout(() => {
            node.style.transition = "opacity .25s ease";
            node.style.opacity = "0";
            window.setTimeout(() => node.remove(), 260);
        }, 3600);
    }

    function consumeFlash() {
        const raw = storageGet(KEYS.flash, sessionStorage);
        if (!raw) {
            return;
        }
        storageRemove(KEYS.flash, sessionStorage);
        try {
            const data = JSON.parse(raw);
            if (data && data.message) {
                toast(data.message, data.type || "");
            }
        } catch (_error) {
            // повреждённое значение — игнорируем
        }
    }

    function reachGoal(name, params) {
        const id = window.DOD_METRIKA_ID;
        if (!id || typeof window.ym !== "function") {
            return;
        }
        try {
            if (params) {
                window.ym(id, "reachGoal", name, params);
            } else {
                window.ym(id, "reachGoal", name);
            }
        } catch (_error) {
            // Метрика не должна ломать интерфейс.
        }
    }

    async function apiFetch(path, options) {
        const opts = options || {};
        const headers = Object.assign(
            { "Accept": "application/json" },
            opts.headers || {}
        );
        if (opts.participantId) {
            headers["X-Participant-Id"] = opts.participantId;
        }
        let body = opts.body;
        if (opts.json !== undefined) {
            headers["Content-Type"] = "application/json";
            body = JSON.stringify(opts.json);
        }

        const response = await fetch(path, {
            method: opts.method || "GET",
            headers: headers,
            body: body,
            cache: "no-store",
            credentials: "same-origin"
        });

        let data = null;
        const contentType = response.headers.get("content-type") || "";
        if (contentType.includes("application/json")) {
            try {
                data = await response.json();
            } catch (_error) {
                data = null;
            }
        }

        if (!response.ok) {
            let message = data && data.detail ? data.detail : "";
            if (Array.isArray(message)) {
                message = message.map(item => item.msg || "").join("; ");
            }
            const error = new Error(message || "Сервер вернул ошибку " + response.status);
            error.httpStatus = response.status;
            error.code = data && data.status ? data.status : "";
            error.data = data;
            throw error;
        }
        return data;
    }

    function openModal(modal) {
        if (!modal) {
            return;
        }
        modal.hidden = false;
        document.body.classList.add("modal-open");
        const focusable = modal.querySelector("input, select, textarea, button");
        if (focusable) {
            window.setTimeout(() => focusable.focus(), 30);
        }
    }

    function closeModal(modal) {
        if (!modal) {
            return;
        }
        modal.hidden = true;
        if (!document.querySelector(".modal:not([hidden])")) {
            document.body.classList.remove("modal-open");
        }
    }

    function setupModals() {
        document.addEventListener("click", event => {
            const closeButton = event.target.closest("[data-close-modal]");
            if (closeButton) {
                const modal = closeButton.closest(".modal");
                closeModal(modal);
                return;
            }
            if (event.target.classList && event.target.classList.contains("modal")) {
                closeModal(event.target);
            }
        });

        document.addEventListener("keydown", event => {
            if (event.key === "Escape") {
                document
                    .querySelectorAll(".modal:not([hidden])")
                    .forEach(modal => closeModal(modal));
            }
        });
    }

    function setupLogout() {
        document.querySelectorAll("[data-logout]").forEach(button => {
            button.addEventListener("click", async () => {
                try {
                    await apiFetch("/api/admin/logout", { method: "POST" });
                } finally {
                    window.location.href = "/admin/login";
                }
            });
        });
    }

    function normalizeCode(value) {
        return (value || "").trim().toUpperCase();
    }

    /* Главная страница ----------------------------------------------------- */

    function setupHome() {
        const data = window.DOD_HOME;
        if (!data) {
            return;
        }

        const startButton = document.getElementById("start-route");
        const openRestoreButton = document.getElementById("open-restore");
        const sessionModal = document.getElementById("session-modal");
        const restoreModal = document.getElementById("restore-modal");
        const sessionForm = document.getElementById("session-form");
        const restoreForm = document.getElementById("restore-form");
        const sessionInput = document.getElementById("session-code");
        const sessionError = document.getElementById("session-error");
        const sessionSubmit = document.getElementById("session-submit");
        const restoreInput = document.getElementById("ticket-code-input");
        const restoreError = document.getElementById("restore-error");
        const restoreSubmit = document.getElementById("restore-submit");
        const continueBlock = document.getElementById("continue-block");

        if (storageGet(KEYS.participant)) {
            if (continueBlock) {
                continueBlock.hidden = false;
            }
        }

        if (openRestoreButton && restoreModal) {
            if (data.openRestore) {
                openModal(restoreModal);
            }
            openRestoreButton.addEventListener("click", () => openModal(restoreModal));
        }

        async function startWithSession(sessionCode) {
            const code = normalizeCode(sessionCode);
            if (!/^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{6}$/.test(code)) {
                sessionError.textContent = "Код состоит из 6 символов без I, O, 0 и 1.";
                sessionInput.focus();
                return;
            }
            sessionError.textContent = "";
            sessionSubmit.disabled = true;
            sessionSubmit.textContent = "Создаём маршрут…";
            try {
                const progress = await apiFetch("/api/participant/init", {
                    method: "POST",
                    json: { session_code: code }
                });
                storageSet(KEYS.participant, progress.participant_id);
                storageSet(KEYS.ticket, progress.ticket_code);
                storageSet(KEYS.session, code);
                window.location.href = "/route";
            } catch (error) {
                sessionError.textContent = error.message;
                sessionSubmit.disabled = false;
                sessionSubmit.textContent = "Начать маршрут";
            }
        }

        if (startButton) {
            startButton.addEventListener("click", () => {
                const querySession = normalizeCode(data.sessionCode || "");
                if (/^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{6}$/.test(querySession)) {
                    startWithSession(querySession);
                    return;
                }
                if (sessionModal) {
                    openModal(sessionModal);
                }
            });
        }

        if (sessionForm) {
            sessionForm.addEventListener("submit", event => {
                event.preventDefault();
                startWithSession(sessionInput.value);
            });
        }

        if (restoreForm) {
            restoreForm.addEventListener("submit", async event => {
                event.preventDefault();
                const code = normalizeCode(restoreInput.value);
                if (!/^[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{6}$/.test(code)) {
                    restoreError.textContent = "Код участника состоит из 6 допустимых символов.";
                    restoreInput.focus();
                    return;
                }
                restoreError.textContent = "";
                restoreSubmit.disabled = true;
                restoreSubmit.textContent = "Проверяем…";
                try {
                    const progress = await apiFetch("/api/participant/restore", {
                        method: "POST",
                        json: { ticket_code: code }
                    });
                    storageSet(KEYS.participant, progress.participant_id);
                    storageSet(KEYS.ticket, progress.ticket_code);
                    window.location.href = "/route";
                } catch (error) {
                    restoreError.textContent = error.message;
                    restoreSubmit.disabled = false;
                    restoreSubmit.textContent = "Восстановить маршрут";
                }
            });
        }

        // Клики по ссылкам с Метрикой на главной (если появятся).
        document.querySelectorAll("[data-goal]").forEach(link => {
            link.addEventListener("click", () => reachGoal(link.dataset.goal));
        });
    }

    window.DOD = {
        KEYS: KEYS,
        storageGet: storageGet,
        storageSet: storageSet,
        storageRemove: storageRemove,
        toast: toast,
        reachGoal: reachGoal,
        apiFetch: apiFetch,
        openModal: openModal,
        closeModal: closeModal,
        normalizeCode: normalizeCode
    };

    document.addEventListener("DOMContentLoaded", () => {
        consumeFlash();
        setupModals();
        setupLogout();
        setupHome();

        if ("serviceWorker" in navigator) {
            window.addEventListener("load", () => {
                navigator.serviceWorker.register("/sw.js").catch(() => {
                    // офлайн-режим недоступен, это не критично
                });
            });
        }
    });
})();
