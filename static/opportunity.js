let selectedJobId = null;

    function openModal(id, title) {
      selectedJobId = id;
      document.getElementById("modalTitle").textContent = `Draft Email: ${title}`;
      document.getElementById("emailSubject").value = "";
      document.getElementById("emailBody").value = "";
      document.getElementById("emailModal").classList.add("open");
    }

    function closeModal() {
      document.getElementById("emailModal").classList.remove("open");
    }

    async function generateEmail() {
      const btn = document.getElementById("genBtn");
      btn.disabled = true;
      btn.textContent = "Generating...";
      try {
        const res = await fetch("/api/generate-email", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            opportunity_id: selectedJobId,
            applicant_name: document.getElementById("appName").value || "Applicant",
            applicant_skills: document.getElementById("appSkills").value || "Not specified",
            applicant_background: document.getElementById("appBg").value || "Enthusiastic candidate.",
          }),
        });
        const data = await res.json();
        document.getElementById("emailSubject").value = data.subject || "";
        document.getElementById("emailBody").value = data.body || "";
      } finally {
        btn.disabled = false;
        btn.textContent = "Generate Draft";
      }
    }

    function copyEmail() {
      const subject = document.getElementById("emailSubject").value;
      const body = document.getElementById("emailBody").value;
      navigator.clipboard.writeText(`Subject: ${subject}\n\n${body}`);
      alert("Email copied to clipboard!");
    }