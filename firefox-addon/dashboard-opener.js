// The browser wallet import and token gate are parked for the desktop migration.
chrome.action.onClicked.addListener(() => chrome.tabs.create({url: chrome.runtime.getURL('dashboard.html')}));
