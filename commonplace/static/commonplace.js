const find = document.querySelector("#cp-find");
if (find) {
  const notes = [...document.querySelectorAll(".cp-note")];
  function filterNotes() {
    const search = find.value.trim().toLocaleLowerCase();
    for (const note of notes) {
      note.hidden = !note.querySelector(".cp-text").textContent.toLocaleLowerCase().includes(search);
    }
    document.querySelector("#cp-empty").hidden = notes.some(note => !note.hidden);
  }
  find.addEventListener("input", filterNotes);
  document.querySelectorAll('a[href^="#n-"]').forEach(link => link.addEventListener("click", () => {
    find.value = "";
    filterNotes();
  }));
}
