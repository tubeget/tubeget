(function () {
  "use strict";

  var form = document.getElementById("dl-form");
  var input = document.getElementById("url-input");
  var btn = document.getElementById("fetch-btn");
  var status = document.getElementById("status");
  var result = document.getElementById("result");

  function setStatus(msg, isError) {
    status.textContent = msg || "";
    status.className = "status" + (isError ? " error" : "");
  }

  function fmtDuration(sec) {
    if (sec == null) return "-";
    sec = Math.floor(sec);
    var h = Math.floor(sec / 3600);
    var m = Math.floor((sec % 3600) / 60);
    var s = sec % 60;
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    return h > 0 ? h + ":" + pad(m) + ":" + pad(s) : m + ":" + pad(s);
  }

  function fmtSize(bytes) {
    if (!bytes) return "";
    var units = ["B", "KB", "MB", "GB"];
    var i = 0, v = bytes;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return "（約" + v.toFixed(1) + units[i] + "）";
  }

  function makeButton(fmt, pageUrl) {
    var b = document.createElement("button");
    b.type = "button";
    b.className = "format-btn";
    b.innerHTML = "";
    b.appendChild(document.createTextNode(fmt.label));
    if (fmt.filesize) {
      var small = document.createElement("small");
      small.textContent = fmtSize(fmt.filesize);
      b.appendChild(small);
    }
    b.addEventListener("click", function () {
      var dl = "/api/download?url=" + encodeURIComponent(pageUrl) +
               "&format=" + encodeURIComponent(fmt.id);
      setStatus("変換を開始しました。しばらくするとダウンロードが始まります。");
      window.location.href = dl;
    });
    return b;
  }

  form.addEventListener("submit", function (ev) {
    ev.preventDefault();
    var url = input.value.trim();
    if (!url) { setStatus("URLを入力してください。", true); return; }

    btn.disabled = true;
    result.classList.add("hidden");
    setStatus("動画情報を取得しています…");

    fetch("/api/info?url=" + encodeURIComponent(url))
      .then(function (res) {
        return res.json().then(function (data) {
          if (!res.ok) throw new Error(data.error || "取得に失敗しました。");
          return data;
        });
      })
      .then(function (data) {
        document.getElementById("thumb").src = data.thumbnail || "";
        document.getElementById("video-title").textContent = data.title || "(タイトル不明)";
        document.getElementById("video-uploader").textContent = data.uploader || "";
        document.getElementById("video-duration").textContent = fmtDuration(data.duration);

        var vWrap = document.getElementById("video-formats");
        var aWrap = document.getElementById("audio-formats");
        vWrap.innerHTML = "";
        aWrap.innerHTML = "";
        (data.formats || []).forEach(function (f) {
          (f.kind === "audio" ? aWrap : vWrap).appendChild(makeButton(f, data.webpage_url || url));
        });

        result.classList.remove("hidden");
        setStatus("形式を選ぶとダウンロードが始まります。");
      })
      .catch(function (err) {
        setStatus(err.message || "エラーが発生しました。URLを確認してください。", true);
      })
      .finally(function () { btn.disabled = false; });
  });
})();
