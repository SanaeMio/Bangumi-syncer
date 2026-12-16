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

        // 给 FormValidator 等只认得原生 <select> 的代码用：错误态（aria-invalid /
        // aria-describedby）往按钮上镜像。原生 select 被 aria-hidden，写在它上面的读屏收不到。
        // 按钮原有的 aria-describedby 保留，多个 id 用空格拼接、不重复；清错时只去掉
        // 上一次加上的那个 id。
        var previousErrorId = null;
        function syncAria(describedBy) {
            var ids = (btn.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
            if (previousErrorId) {
                ids = ids.filter(function (id) {
                    return id !== previousErrorId;
                });
            }
            if (describedBy) {
                if (ids.indexOf(describedBy) === -1) ids.push(describedBy);
                previousErrorId = describedBy;
            } else {
                previousErrorId = null;
            }
            if (ids.length) btn.setAttribute("aria-describedby", ids.join(" "));
            else btn.removeAttribute("aria-describedby");
        }
        // 取值变了就顺手清掉空值校验留下的 aria-invalid；
        // aria-describedby 留给 FormValidator 自己清（feedback 节点还在）
        function onChange() {
            sync();
            if (btn.hasAttribute("aria-invalid")) {
                btn.removeAttribute("aria-invalid");
                syncAria(null);
            }
        }
        select._appSelectAria = onChange;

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
                // 面板里的选项是 <button>，Enter/Space 会触发原生 click，选项上的 click 还没冒到
                // document 就已被 panel 的 click 监听接住并拦住（见下方）。展开时也自己收尾并拦住，
                // 避免 Bootstrap 的 Escape 处理（展开时 hide 并还焦点，可能会抢）与这里冲突。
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
                    // 自己调 BS 的 toggle 打开菜单，再拦冒泡：Bootstrap 挂在 document 上的快捷链
                    // 对 ArrowUp / ArrowDown / Enter 会先 show 再 _selectMenuItem 把焦点移到选项上；
                    // 不拦的话同一次按键会再跑一遍，把焦点从按钮上抢走
                    event.stopPropagation();
                    open();
                } else {
                    // 展开时自己选定并收起，同样拦住冒泡
                    event.stopPropagation();
                    var active = activeOption(panel) || selectedItem(panel);
                    if (active) choose(active);
                    else close(true);
                }
                return;
            }
            if (key === "ArrowDown" || key === "ArrowRight") {
                event.preventDefault();
                // Bootstrap 5.3 的 dataApiKeydownHandler 挂在 document 上监听
                // ArrowUp / ArrowDown，只 preventDefault 拦不住它把焦点移到 .dropdown-item
                event.stopPropagation();
                move(1);
                return;
            }
            if (key === "ArrowUp" || key === "ArrowLeft") {
                event.preventDefault();
                event.stopPropagation();
                move(-1);
                return;
            }
            if (key === "Home") {
                event.preventDefault();
                // Home / End 虽然不在 dataApiKeydownHandler 里，仍按同一规则拦住，
                // 避免落到页面级快捷键（滚动 / 其它委托监听）
                event.stopPropagation();
                move(0, "first");
                return;
            }
            if (key === "End") {
                event.preventDefault();
                event.stopPropagation();
                move(0, "last");
                return;
            }
        }

        btn.addEventListener("keydown", onKeydown);
        // 面板里的选项是 <button>，Enter / Space 在选项上会合成原生 click，鼠标点击也是 click。
        // click 到 panel 就拦住，不让它冒到 document 被 Bootstrap 当成「点外面」收起或再高亮；
        // 选中与收起统一由 choose 管（原来写在选项上的 click 监听已合并到这里，
        // 否则一次点击会触发两次 change）。点到面板外的仍走 Bootstrap 的 clearMenus 收起。
        panel.addEventListener("click", function (event) {
            var item = event.target instanceof Element ? event.target.closest("button.dropdown-item") : null;
            event.preventDefault();
            event.stopPropagation();
            if (item) choose(item);
            else close(true);
        });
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

        interceptProgrammaticValue(select, onChange);
        select.addEventListener("change", onChange);
        if (select.form) {
            select.form.addEventListener("reset", function () {
                requestAnimationFrame(onChange);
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
