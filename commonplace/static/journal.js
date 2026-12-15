const composer = document.querySelector("#add");
function openComposer() {
  if (composer && location.hash === "#add") composer.open = true;
}
openComposer();
window.addEventListener("hashchange", openComposer);
document.querySelector("#print")?.addEventListener("click", () => window.print());
document.querySelector("#year").addEventListener("change", event => {
  const url = new URL(location.href);
  url.searchParams.set("year", event.target.value || "0");
  url.hash = "";
  location.href = url.href;
});
for (const field of document.querySelectorAll("[data-note]")) {
  field.addEventListener("change", async () => {
    const file = field.files[0];
    if (!file) return;
    const status = field.closest("details").querySelector("[role=status]");
    field.disabled = true;
    status.textContent = "Preparing photo…";
    try {
      if (!["image/jpeg","image/png","image/webp"].includes(file.type) || file.size > 30000000) throw Error();
      const src = await createImageBitmap(file);
      const scale = Math.min(1, 1700 / Math.max(src.width, src.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(src.width * scale));
      canvas.height = Math.max(1, Math.round(src.height * scale));
      canvas.getContext("2d").drawImage(src, 0, 0, canvas.width, canvas.height);
      src.close();
      const image = await new Promise(done => canvas.toBlob(done,"image/jpeg",.87));
      if (!image || image.size > 4000000) throw Error();
      const result = await fetch("/journal/image/"+field.dataset.note, {
        method:"POST",body:image,credentials:"same-origin",redirect:"error"
      });
      if (!result.ok) throw Error();
      location.replace(location.pathname + location.search + "#j-" + field.dataset.note);
      location.reload();
    } catch {
      status.textContent = "Couldn’t save that photo. Try a smaller JPEG, PNG or WebP.";
      field.disabled = false;
    }
  });
}
