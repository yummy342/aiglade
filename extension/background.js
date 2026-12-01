/* Chrome/Edge 共用：优先侧边栏，不支持时退回弹窗 */
const hasSidePanel = !!(chrome.sidePanel && chrome.sidePanel.open);

if (chrome.sidePanel && chrome.sidePanel.setPanelBehavior) {
  chrome.sidePanel
    .setPanelBehavior({openPanelOnActionClick: true})
    .catch(() => {});
}

chrome.action.onClicked.addListener(async (tab) => {
  if (hasSidePanel) {
    try {
      await chrome.sidePanel.open({tabId: tab.id});
      return;
    } catch (e) {
      /* fall through */
    }
  }
  chrome.windows.create({
    url: chrome.runtime.getURL('sidepanel.html'),
    type: 'popup',
    width: 440,
    height: 760,
  });
});
