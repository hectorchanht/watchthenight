/**
 * @dawn-studio/scroll-reveal-nav — the Dawn Studio scroll chrome.
 *
 * THE RULE (Hector 2026-11-17, standing, all repos): the chrome is ONE
 * horizontally-scrollable row, however many tabs/filters it holds.
 * Scrolling DOWN never moves the nav — it sits in the page flow and the
 * reader scrolls past it naturally. Scrolling UP a little (intent: jump
 * page / search) reveals it FULLY at the viewport top at once. Scrolling
 * down again, it rides away WITH the content 1:1 — the scroll moves it,
 * never an animation — until it docks back into the flow.
 *
 * This module is the single source of truth for that behaviour. The pure
 * state machine (createNavMachine) is framework-free and unit-tested;
 * scrollRevealNav is the thin DOM binding.
 */
export function createNavMachine(opts) {
    const tolerance = opts.tolerance ?? 5;
    let height = Math.max(0, opts.height);
    let mode = 'docked';
    let lastY = 0;
    let ride = 0;
    const state = () => ({ mode, translateY: mode === 'floating' && ride > 0 ? -ride : 0 });
    return {
        get state() { return state(); },
        scrollTo(rawY) {
            const y = Math.max(0, rawY); // clamp: iOS rubber-band reports negatives
            const dy = y - lastY;
            if (Math.abs(dy) < tolerance)
                return state(); // hysteresis: baseline untouched
            if (y <= height) {
                mode = 'docked';
                ride = 0;
            }
            else if (dy < 0) {
                mode = 'floating';
                ride = 0; // any real scroll up = full reveal, at once
            }
            else if (mode === 'floating') {
                ride = Math.min(height, ride + dy); // ride away 1:1 with the content
                if (ride >= height) {
                    mode = 'docked';
                    ride = 0;
                }
            }
            lastY = y;
            return state();
        },
        reveal() {
            if (lastY > height) {
                mode = 'floating';
                ride = 0;
            }
            return state();
        },
        reset(rawY) { lastY = Math.max(0, rawY); },
        setHeight(h) {
            height = Math.max(0, h);
            if (ride > height)
                ride = height;
        },
    };
}
/**
 * Bind the machine to a bar element. The bar must be in the document flow
 * (first chrome element). While floating, a same-height placeholder holds
 * its flow position so the page never jumps. Pair with nav.css.
 */
export function scrollRevealNav(bar, opts = {}) {
    const placeholder = document.createElement('div');
    placeholder.className = 'srn-placeholder';
    placeholder.style.height = `${bar.offsetHeight}px`;
    placeholder.style.display = 'none';
    bar.after(placeholder);
    const machine = createNavMachine({ height: bar.offsetHeight, tolerance: opts.tolerance });
    machine.reset(window.scrollY);
    let appliedMode = 'docked';
    let appliedTy = 0;
    function apply() {
        const s = machine.state;
        if (s.mode !== appliedMode) {
            appliedMode = s.mode;
            const floating = s.mode === 'floating';
            bar.classList.toggle('srn-floating', floating);
            placeholder.style.display = floating ? 'block' : 'none';
        }
        if (s.translateY !== appliedTy) {
            appliedTy = s.translateY;
            bar.style.transform = s.mode === 'floating' ? `translateY(${s.translateY}px)` : '';
        }
    }
    let ticking = false;
    function onScroll() {
        if (ticking)
            return;
        ticking = true;
        requestAnimationFrame(() => { ticking = false; machine.scrollTo(window.scrollY); apply(); });
    }
    function onFocusIn() { machine.reveal(); apply(); }
    function onHash() { machine.reset(window.scrollY); }
    function onResize() {
        placeholder.style.height = `${bar.offsetHeight}px`;
        machine.setHeight(bar.offsetHeight);
    }
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onResize);
    window.addEventListener('hashchange', onHash);
    bar.addEventListener('focusin', onFocusIn);
    return {
        machine,
        reveal() { machine.reveal(); apply(); },
        destroy() {
            window.removeEventListener('scroll', onScroll);
            window.removeEventListener('resize', onResize);
            window.removeEventListener('hashchange', onHash);
            bar.removeEventListener('focusin', onFocusIn);
            bar.classList.remove('srn-floating');
            bar.style.transform = '';
            placeholder.remove();
        },
    };
}
scrollRevealNav(document.querySelector('header.scroll-reveal-nav'));
