  // A permanent exhibition can't have an end date: clear and lock the field.
  (function () {
    const permanent = document.getElementById("new-ex-permanent");
    const end = document.getElementById("new-ex-end");
    permanent.addEventListener("change", function () {
      end.disabled = permanent.checked;
      if (permanent.checked) end.value = "";
    });
  })();
