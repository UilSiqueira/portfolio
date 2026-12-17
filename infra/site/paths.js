// CloudFront Function (viewer request): clean addresses for files in a private bucket,
// which has no directory indexes of its own.
function handler(event) {
  var request = event.request;
  var uri = request.uri;

  // The landing page, focused on one track: the page reads the path.
  if (uri === "/ai" || uri === "/ai/" || uri === "/systems" || uri === "/systems/") {
    request.uri = "/index.html";
    return request;
  }

  // A folder without its slash: redirect, so the page's relative links resolve.
  if (uri === "/demos/kafka" || uri === "/demos/redis") {
    var query = [];
    for (var key in request.querystring) {
      query.push(encodeURIComponent(key) + "=" + encodeURIComponent(request.querystring[key].value));
    }
    return {
      statusCode: 301,
      statusDescription: "Moved Permanently",
      headers: { location: { value: uri + "/" + (query.length ? "?" + query.join("&") : "") } },
    };
  }

  if (uri.endsWith("/")) request.uri = uri + "index.html";
  return request;
}
