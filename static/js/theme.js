// 主题管理器 —— 浅/深色主题与主色调切换（含 View Transitions 动画）

// ========== 主题管理器 ==========

class ThemeManager {
    constructor() {
        this.THEME_KEY = 'app-theme';
        this.COLOR_KEY = 'app-color';
        this.COLORS = {
            sakura:    '#f3a2a8',
            amber:     '#f78c50',
            sakuragi:  '#e9485e',
            sanae:     '#8cb48c',
            hatsune:   '#39C5BB',
            tianyi:    '#00a2ff',
            violet:    '#a682e6'
        };
        this._deprecatedColors = { eggyolk: 'sakura', sapphire: 'sakura' };
        this._listeners = [];
        this._systemDark = window.matchMedia('(prefers-color-scheme: dark)');
        var self = this;
        this._migrateDeprecatedColor();
        this._systemDark.addEventListener('change', function() {
            if (!localStorage.getItem(self.THEME_KEY)) {
                self._apply(self._systemDark.matches ? 'dark' : 'light');
            }
        });
    }

    _migrateDeprecatedColor() {
        var stored = localStorage.getItem(this.COLOR_KEY);
        if (!stored) return;
        var migrated = this._deprecatedColors[stored];
        if (migrated) {
            localStorage.setItem(this.COLOR_KEY, migrated);
            document.documentElement.setAttribute('data-color', migrated);
            return;
        }
        if (!this.COLORS[stored]) {
            localStorage.setItem(this.COLOR_KEY, 'sakura');
            document.documentElement.setAttribute('data-color', 'sakura');
        }
    }

    /** 实际生效的主题（含系统跟随） */
    getTheme() {
        var stored = localStorage.getItem(this.THEME_KEY);
        if (stored === 'light' || stored === 'dark') return stored;
        return this._systemDark.matches ? 'dark' : 'light';
    }

    /** 是否跟随系统 */
    isSystem() {
        return !localStorage.getItem(this.THEME_KEY);
    }

    /** 恢复跟随系统 */
    followSystem() {
        localStorage.removeItem(this.THEME_KEY);
        this._apply(this._systemDark.matches ? 'dark' : 'light');
    }

    _apply(theme) {
        document.documentElement.setAttribute('data-theme', theme);
        this._notify();
    }

    setTheme(theme) {
        localStorage.setItem(this.THEME_KEY, theme);
        this._apply(theme);
    }

    toggleTheme(triggerEl) {
        const newTheme = this.getTheme() === 'light' ? 'dark' : 'light';
        const prefersReduced = window.prefersReducedMotion();
        if (prefersReduced || !triggerEl) {
            this.setTheme(newTheme);
            return;
        }
        this._animateThemeSwitch(triggerEl, newTheme);
    }

    /** 连续点击时跳过上一次未完成的 View Transition，让最后一次选择立即生效 */
    _skipActiveTransition() {
        var active = this.__activeTransition;
        this.__activeTransition = null;
        if (!active) return;
        try {
            if (active.anim) active.anim.cancel();
            if (active.transition && typeof active.transition.skipTransition === 'function') {
                active.transition.skipTransition();
            }
        } catch (e) { /* 过渡已结束 */ }
    }

    _animateThemeSwitch(triggerEl, newTheme) {
        var self = this;
        var x, y;

        if (triggerEl) {
            var rect = triggerEl.getBoundingClientRect();
            x = rect.left + rect.width / 2;
            y = rect.top + rect.height / 2;
        } else {
            x = window.innerWidth / 2;
            y = window.innerHeight / 2;
        }

        var prefersReduced = window.prefersReducedMotion();
        var hidden = document.visibilityState === 'hidden';

        // 优先使用 View Transitions API（Chrome 111+）：以按钮为起点扩散，上限 320ms
        if (!prefersReduced && !hidden && 'startViewTransition' in document) {
            this._skipActiveTransition();
            var radius = Math.hypot(
                Math.max(x, window.innerWidth - x),
                Math.max(y, window.innerHeight - y)
            );
            var clipFrom = 'circle(0px at ' + x + 'px ' + y + 'px)';
            var clipTo = 'circle(' + radius + 'px at ' + x + 'px ' + y + 'px)';

            var transition = document.startViewTransition(function() {
                self.setTheme(newTheme);
            });
            var active = { transition: transition, anim: null };
            this.__activeTransition = active;

            transition.ready.then(function() {
                if (self.__activeTransition !== active) return;
                var target = document.documentElement.animate(
                    { clipPath: [clipFrom, clipTo] },
                    { duration: 320, easing: 'cubic-bezier(0.4, 0, 0.2, 1)', fill: 'forwards', pseudoElement: '::view-transition-new(root)' }
                );
                active.anim = target;
                target.finished.then(function() {
                    target.cancel();
                }).catch(function() {});
            }).catch(function() {});
            return;
        }

        // 无 View Transitions / 减少动效 / 页面隐藏：直接落到最终态
        this.setTheme(newTheme);
    }

    getColor() {
        return localStorage.getItem(this.COLOR_KEY) || 'sakura';
    }

    setColor(color) {
        if (!this.COLORS[color]) return;
        localStorage.setItem(this.COLOR_KEY, color);
        document.documentElement.setAttribute('data-color', color);
        this._notify();
    }

    setColorAnimated(color, triggerEl) {
        if (!this.COLORS[color]) return;
        if (this.getColor() === color) return;
        var prefersReduced = window.prefersReducedMotion();
        var hidden = document.visibilityState === 'hidden';
        if (prefersReduced || !triggerEl || hidden) { this.setColor(color); return; }

        var self = this;
        var rect = triggerEl.getBoundingClientRect();
        var x = rect.left + rect.width / 2;
        var y = rect.top + rect.height / 2;

        if ('startViewTransition' in document) {
            this._skipActiveTransition();
            var radius = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y));
            var transition = document.startViewTransition(function() { self.setColor(color); });
            var active = { transition: transition, anim: null };
            this.__activeTransition = active;
            transition.ready.then(function() {
                if (self.__activeTransition !== active) return;
                var target = document.documentElement.animate(
                    { clipPath: ['circle(0px at ' + x + 'px ' + y + 'px)', 'circle(' + radius + 'px at ' + x + 'px ' + y + 'px)'] },
                    { duration: 160, easing: 'cubic-bezier(0.4, 0, 0.2, 1)', fill: 'forwards', pseudoElement: '::view-transition-new(root)' }
                );
                active.anim = target;
                target.finished.then(function() {
                    target.cancel();
                }).catch(function() {});
            }).catch(function() {});
            return;
        }

        // 无 View Transitions：直接换根属性，只让表面色做一次 160ms 淡变
        // （不克隆整页、不打断页面里其他动画）
        document.documentElement.classList.add('is-color-fading');
        this.setColor(color);
        window.setTimeout(function() {
            document.documentElement.classList.remove('is-color-fading');
        }, 200);
    }

    getPrimaryColor() {
        var css = getComputedStyle(document.documentElement).getPropertyValue('--app-primary').trim();
        if (css) return css;
        return this.COLORS[this.getColor()] || this.COLORS.sakura;
    }

    getColors() {
        return this.COLORS;
    }

    onChange(fn) {
        this._listeners.push(fn);
    }

    _notify() {
        this._listeners.forEach(fn => fn());
    }
}

window.themeManager = new ThemeManager();
