const menuTabs = Array.from(document.querySelectorAll('.menu-list [role="tab"]'));

function selectMenu(selected) {
  for (const tab of menuTabs) {
    const active = tab === selected;
    const panel = document.getElementById(tab.getAttribute("aria-controls"));
    tab.setAttribute("aria-selected", String(active));
    tab.tabIndex = active ? 0 : -1;
    panel.hidden = !active;
  }
}

for (const [index, tab] of menuTabs.entries()) {
  tab.addEventListener("click", () => selectMenu(tab));
  tab.addEventListener("keydown", event => {
    const destinations = {
      ArrowRight: (index + 1) % menuTabs.length,
      ArrowLeft: (index + menuTabs.length - 1) % menuTabs.length,
      Home: 0,
      End: menuTabs.length - 1
    };
    if (!Object.hasOwn(destinations, event.key)) return;
    event.preventDefault();
    const next = menuTabs[destinations[event.key]];
    selectMenu(next);
    next.focus();
  });
}
