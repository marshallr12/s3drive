// Open cross-origin links in a new window, globally for the whole book.
// Tags every absolute http(s) link whose hostname differs from this page's.
(function () {
  "use strict";
  function tagExternalLinks() {
    document.querySelectorAll('a[href^="http"]').forEach(function (link) {
      if (link.hostname && link.hostname !== window.location.hostname) {
        link.setAttribute("target", "_blank");
        link.setAttribute("rel", "noopener noreferrer");
      }
    });
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", tagExternalLinks);
  } else {
    tagExternalLinks();
  }
})();
