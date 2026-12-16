// 把原生 <select class="form-select"> 换成自定义下拉，保留原 select 的 id / name / change。
//
// 可访问性：按钮是 role="combobox"（aria-expanded / aria-controls / aria-activedescendant），
// 面板是 role="listbox"，选项是 role="option"（aria-selected）。原生 select 留作表单取值来源，
// 本身 visually-hidden + aria-hidden，键盘交互全部由按钮 + 面板承担：
//   - 方向键 / Home / End 移动高亮项（未展开时先展开）
//   - Enter / Space 在按钮上展开、在面板里选定；Tab 选定并关闭
//   - Escape 关闭并把焦点拉回按钮
(function () {
    var valueDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
    var indexDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "selectedIndex");
    var seq = 0;

    function optionLabel(opt) {
        return (opt && (opt.textContent || opt.label || opt.value) || "").trim();
    }

    function interceptProgrammaticValue(select, sync) {
        if (!valueDesc || !valueDesc.get || !valueDesc.set) return;
        Object.defineProperty(select, "value", {
            configurable: true,
            enumerable: true,
            get: function () {
                return valueDesc.get.call(select);
            },
            set: function (next) {
                valueDesc.set.call(select, next);
                sync();
            },
        });
        if (!indexDesc || !indexDesc.get || !indexDesc.set) return;
        Object.defineProperty(select, "selectedIndex", {
            configurable: true,
            enumerable: true,
            get: function () {
                return indexDesc.get.call(select);
            },
            set: function (next) {
                indexDesc.set.call(select, next);
                sync();
            },
        });
    }

    /** 给面板与选项写上 ARIA 角色（listbox / option） */
    function applyRoles(listbox) {
        listbox.setAttribute("role", "listbox");
        Array.prototype.forEach.call(listbox.children, function (item) {
            item.setAttribute("role", "option");
            item.setAttribute("aria-selected", item.classList.contains("active") ? "true" : "false");
        });
    }

    function isOpen(btn) {
        return btn.getAttribute("aria-expanded") === "true";
    }

    /** 面板里当前可选的选项（跳过 disabled 项） */
    function optionItems(panel) {
        return Array.prototype.slice.call(panel.children).filter(function (item) {
            return item.getAttribute("role") === "option" && !item.disabled;
        });
    }

    function activeOption(panel) {
        var id = panel.getAttribute("aria-activedescendant");
        if (!id) return null;
        var items = optionItems(panel);
        for (var i = 0; i < items.length; i += 1) {
            if (items[i].id === id) return items[i];
        }
        return null;
    }

    function selectedItem(panel) {
        var items = optionItems(panel);
        for (var i = 0; i < items.length; i += 1) {
            if (items[i].classList.contains("active")) return items[i];
        }
        return items[0] || null;
    }

    function setActive(panel, btn, item) {
        optionItems(panel).forEach(function (other) {
            other.classList.toggle("is-active", other === item);
        });
        if (item) {
            panel.setAttribute("aria-activedescendant", item.id);
            btn.setAttribute("aria-activedescendant", item.id);
            if (item.scrollIntoView) item.scrollIntoView({ block: "nearest" });
        } else {
            panel.removeAttribute("aria-activedescendant");
            btn.removeAttribute("aria-activedescendant");
        }
    }

    function rebuildPanel(select, panel, labelEl, btn) {
        panel.replaceChildren();
        var current = null;
        applyRoles(panel);
        Array.prototype.forEach.call(select.options, function (opt) {
            if (opt.hidden) return;
            var item = document.createElement("button");
            item.type = "button";
            item.className = "dropdown-item" + (opt.selected ? " active" : "");
            item.textContent = optionLabel(opt);
            item.disabled = opt.disabled;
            item.setAttribute("role", "option");
            item.setAttribute("aria-selected", opt.selected ? "true" : "false");
            item.id = panel.id + "-opt-" + panel.childElementCount;
            item.addEventListener("click", function () {
                if (select.value !== opt.value) {
                    select.value = opt.value;
                    select.dispatchEvent(new Event("change", { bubbles: true }));
                }
            });
            panel.appendChild(item);
            if (opt.selected) current = item;
        });
        var selected = select.options[select.selectedIndex];
        if (labelEl) labelEl.textContent = optionLabel(selected) || "";
        // 面板未展开时保持 activedescendant 指向当前选中项，读屏能报出当前值
        if (btn && !isOpen(btn)) setActive(panel, btn, current);
    }

    function enhance(select) {
        if (!select || select.dataset.appSelect === "1" || select.multiple) return;
        select.dataset.appSelect = "1";
        seq += 1;
        var uid = "app-select-" + seq;

        var wrap = document.createElement("div");
        wrap.className = "dropdown app-select-host";
        select.parentNode.insertBefore(wrap, select);
        wrap.appendChild(select);
        select.classList.add("visually-hidden");
        select.tabIndex = -1;
        select.setAttribute("aria-hidden", "true");

        var btn = document.createElement("button");
        btn.type = "button";
        btn.className = "app-select";
        btn.id = uid + "-btn";
        btn.setAttribute("data-bs-toggle", "dropdown");
        btn.setAttribute("data-bs-display", "static");
        btn.setAttribute("aria-expanded", "false");
        btn.setAttribute("aria-haspopup", "listbox");
        btn.setAttribute("role", "combobox");
        btn.setAttribute("aria-controls", uid + "-panel");
        btn.disabled = select.disabled;

        // 标签上的 for 指向的原 select 已 aria-hidden，把它的文字带过来当按钮的可访问名
        var labelledBy = select.getAttribute("aria-labelledby");
        if (labelledBy) {
            btn.setAttribute("aria-labelledby", labelledBy);
        } else {
            var labelText = "";
            if (select.labels && select.labels.length) {
                labelText = (select.labels[0].textContent || "").trim();
            }
            if (!labelText) {
                // 只包一层没有 label 的 select（老模板 / 插件动态插入的控件）兜底用 aria-label
                var field = select.closest("[class*='col-']") || select.parentNode;
                var labelEl2 = field && field.querySelector ? field.querySelector("label") : null;
                labelText = labelEl2 ? (labelEl2.textContent || "").trim() : "";
            }
            if (!labelText) {
                var aria = select.getAttribute("aria-label");
                if (aria) labelText = aria.trim();
            }
            if (labelText) btn.setAttribute("aria-label", labelText);
        }

        var labelEl = document.createElement("span");
        var icon = document.createElement("i");
        icon.className = "bi bi-chevron-down";
        icon.setAttribute("aria-hidden", "true");
        btn.appendChild(labelEl);
        btn.appendChild(icon);

        var menu = document.createElement("div");
        menu.className = "dropdown-menu";
        var panel = document.createElement("div");
        panel.className = "dropdown-menu__panel";
        panel.id = uid + "-panel";
        menu.appendChild(panel);
        wrap.appendChild(btn);
        wrap.appendChild(menu);

        function sync() {
            rebuildPanel(select, panel, labelEl, btn);
            btn.disabled = select.disabled;
        }

        var keyboardClosing = false;

        function close(keepFocus) {
            var instance = window.bootstrap && window.bootstrap.Dropdown
                ? window.bootstrap.Dropdown.getInstance(btn)
                : null;
            if (instance && isOpen(btn)) {
                keyboardClosing = !!keepFocus;
                instance.hide();
            }
        }

        function choose(item) {
            if (!item || item.disabled) return;
            var index = optionItems(panel).indexOf(item);
            var optionIndex = -1;
            var count = -1;
            Array.prototype.forEach.call(select.options, function (opt) {
                if (opt.hidden) return;
                count += 1;
                if (count === index) optionIndex = opt.index;
            });
            if (optionIndex >= 0 && select.selectedIndex !== optionIndex) {
                select.value = select.options[optionIndex].value;
                select.dispatchEvent(new Event("change", { bubbles: true }));
            }
            close(true);
            btn.focus();
        }

        function open() {
            if (isOpen(btn)) return;
            btn.click();
            setActive(panel, btn, selectedItem(panel));
        }

        function move(step, edge) {
            if (!isOpen(btn)) {
                open();
                return;
            }
            var items = optionItems(panel);
            if (!items.length) return;
            var current = activeOption(panel) || selectedItem(panel) || items[0];
            var index = items.indexOf(current);
            var next;
            if (edge === "first") next = 0;
            else if (edge === "last") next = items.length - 1;
            else next = Math.min(items.length - 1, Math.max(0, index + step));
            setActive(panel, btn, items[next]);
        }

        function onKeydown(event) {
            var key = event.key;
            if (key === "Tab") {
                // 面板开着时 Tab 收尾：收起但焦点仍交给按钮（再按 Tab 才离开）
                if (isOpen(btn)) {
                    event.preventDefault();
                    close(true);
                    btn.focus();
                }
                return;
            }
            if (key === "Escape") {
                // 只处理面板展开的情况；未展开时把 Escape 留给弹窗等上层容器。
                // 面板里的选项是 <button>，Enter/Space 会触发原生 click，click 冒泡到
                // document 后被 Bootstrap 的下拉 data-api 当成「点外面」先收起面板，
                // 所以这里在展开时自己收尾并拦住冒泡，避免走那条路径把焦点弄丢。
                if (isOpen(btn)) {
                    event.preventDefault();
                    event.stopPropagation();
                    close(true);
                }
                return;
            }
            if (key === "Enter" || key === " " || key === "Spacebar") {
                event.preventDefault();
                if (!isOpen(btn)) {
                    open();
                } else {
                    var active = activeOption(panel) || selectedItem(panel);
                    if (active) choose(active);
                }
                return;
            }
            if (key === "ArrowDown" || key === "ArrowRight") {
                event.preventDefault();
                move(1);
                return;
            }
            if (key === "ArrowUp" || key === "ArrowLeft") {
                event.preventDefault();
                move(-1);
                return;
            }
            if (key === "Home") {
                event.preventDefault();
                move(0, "first");
                return;
            }
            if (key === "End") {
                event.preventDefault();
                move(0, "last");
                return;
            }
        }

        btn.addEventListener("keydown", onKeydown);
        panel.addEventListener("keydown", onKeydown);
        btn.addEventListener("shown.bs.dropdown", function () {
            setActive(panel, btn, selectedItem(panel));
        });
        btn.addEventListener("hidden.bs.dropdown", function () {
            // 收起时高亮回到当前选中项
            var current = null;
            var items = optionItems(panel);
            for (var i = 0; i < items.length; i += 1) {
                if (items[i].classList.contains("active")) current = items[i];
            }
            setActive(panel, btn, current);
            // Bootstrap 收起后按自身规则还焦点（返回最近一次事件 target）；键盘操作时
            // 事件 target 常是面板里的选项，焦点不能留在已隐藏的面板上。
            if (keyboardClosing) {
                keyboardClosing = false;
                btn.focus();
            }
        });

        interceptProgrammaticValue(select, sync);
        select.addEventListener("change", sync);
        if (select.form) {
            select.form.addEventListener("reset", function () {
                requestAnimationFrame(sync);
            });
        }
        new MutationObserver(sync).observe(select, {
            childList: true,
            subtree: true,
            attributes: true,
            attributeFilter: ["disabled", "selected"],
        });
        sync();
    }

    function enhanceAll(root) {
        (root.querySelectorAll ? root : document).querySelectorAll("select.form-select").forEach(enhance);
    }

    enhanceAll(document);
    new MutationObserver(function (records) {
        records.forEach(function (record) {
            record.addedNodes.forEach(function (node) {
                if (node.nodeType !== 1) return;
                if (node.matches && node.matches("select.form-select")) enhance(node);
                else if (node.querySelectorAll) enhanceAll(node);
            });
        });
    }).observe(document.documentElement, { childList: true, subtree: true });
})();
