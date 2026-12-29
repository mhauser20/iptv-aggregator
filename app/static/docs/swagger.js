"use strict";
// the password typed into Authorize is kept in memory only (persistAuthorization stays off)
SwaggerUIBundle({
  url: "openapi.json", dom_id: "#docs", deepLinking: true, filter: true,
  docExpansion: "none", defaultModelsExpandDepth: 0, displayRequestDuration: true,
});
