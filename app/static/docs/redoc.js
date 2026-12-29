"use strict";
Redoc.init("openapi.json", { hideDownloadButton: false, sortRequiredPropsFirst: true,
  theme: { typography: { fontFamily: "system-ui, sans-serif", headings: { fontFamily: "system-ui, sans-serif" } } } },
  document.getElementById("docs"));
