const root = document.documentElement;
const themeToggle = document.querySelector("#theme-toggle");
const menuToggle = document.querySelector("#menu-toggle");
const navMenu = document.querySelector("#primary-menu");
const messageForm = document.querySelector("#message-form");

function setTheme(theme) {
  root.dataset.theme = theme;
  const isDark = theme === "dark";
  themeToggle.setAttribute("aria-label", `Switch to ${isDark ? "light" : "dark"} theme`);
  themeToggle.title = `Switch to ${isDark ? "light" : "dark"} theme`;
  document.querySelector('meta[name="theme-color"]').content = isDark ? "#111d30" : "#102a56";
}

let savedTheme = null;
try {
  savedTheme = localStorage.getItem("golu-portfolio-theme");
} catch (error) {
  console.warn("Theme preference could not be read from local storage.", error);
}
setTheme(savedTheme === "dark" ? "dark" : "light");

themeToggle.addEventListener("click", () => {
  const nextTheme = root.dataset.theme === "dark" ? "light" : "dark";
  setTheme(nextTheme);
  try {
    localStorage.setItem("golu-portfolio-theme", nextTheme);
  } catch (error) {
    console.warn("Theme preference could not be saved to local storage.", error);
  }
});

function closeMenu() {
  navMenu.classList.remove("is-open");
  menuToggle.setAttribute("aria-expanded", "false");
  menuToggle.setAttribute("aria-label", "Open navigation menu");
}

menuToggle.addEventListener("click", () => {
  const isOpen = menuToggle.getAttribute("aria-expanded") === "true";
  menuToggle.setAttribute("aria-expanded", String(!isOpen));
  menuToggle.setAttribute("aria-label", isOpen ? "Open navigation menu" : "Close navigation menu");
  navMenu.classList.toggle("is-open", !isOpen);
});

navMenu.querySelectorAll("a").forEach((link) => link.addEventListener("click", closeMenu));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && menuToggle.getAttribute("aria-expanded") === "true") {
    closeMenu();
    menuToggle.focus();
  }
});

const revealElements = document.querySelectorAll(".reveal");
if ("IntersectionObserver" in window && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
  const revealObserver = new IntersectionObserver((entries, observer) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      }
    });
  }, { threshold: 0.12 });
  revealElements.forEach((element) => revealObserver.observe(element));
} else {
  revealElements.forEach((element) => element.classList.add("is-visible"));
}

const contactMethodInputs = [...messageForm.querySelectorAll('input[name="contactMethods"]')];
const methodFields = {
  instagram: document.querySelector("#instagram-field"),
  telegram: document.querySelector("#telegram-field"),
  whatsapp: document.querySelector("#whatsapp-field"),
};
const messageInput = document.querySelector("#message");
const messageCount = document.querySelector("#message-count");

function clearFieldError(input, errorElement) {
  input.removeAttribute("aria-invalid");
  errorElement.textContent = "";
}

function updateContactFields() {
  contactMethodInputs.forEach((checkbox) => {
    const field = methodFields[checkbox.value];
    field.hidden = !checkbox.checked;
    if (!checkbox.checked) {
      field.querySelectorAll("input").forEach((input) => input.value = "");
      field.querySelectorAll(".field-error").forEach((error) => error.textContent = "");
      field.querySelectorAll("input").forEach((input) => input.removeAttribute("aria-invalid"));
    }
  });
  document.querySelector("#contact-method-error").textContent = "";
}

contactMethodInputs.forEach((checkbox) => checkbox.addEventListener("change", updateContactFields));

messageInput.addEventListener("input", () => {
  messageCount.textContent = `${messageInput.value.length} / 500`;
});

function showError(input, errorElement, message) {
  input.setAttribute("aria-invalid", "true");
  errorElement.textContent = message;
}

function validateContactId({ input, errorElement, label }) {
  const contactId = input.value.trim();
  clearFieldError(input, errorElement);
  if (!contactId) return "";
  if (contactId.length > 79) {
    showError(input, errorElement, `${label} must be 79 characters or fewer.`);
    return null;
  }
  return contactId;
}

function validateWhatsApp() {
  const numberInput = document.querySelector("#whatsapp-number");
  const errorElement = document.querySelector("#whatsapp-error");
  const number = numberInput.value.replace(/\D/g, "");
  clearFieldError(numberInput, errorElement);
  numberInput.removeAttribute("aria-invalid");
  if (!/^\d{10}$/.test(number)) {
    showError(numberInput, errorElement, "Enter your 10-digit WhatsApp number.");
    return null;
  }
  return `+91${number}`;
}

async function submitMessage(data) {
  const response = await fetch("/api/messages", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) {
    const errorMessage = typeof result.detail === "string"
      ? result.detail
      : "Please review your details and try sending the message again.";
    throw new Error(errorMessage);
  }
  return result;
}

messageForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const status = document.querySelector("#form-status");
  const nameInput = document.querySelector("#name");
  const nameError = document.querySelector("#name-error");
  const messageError = document.querySelector("#message-error");
  const contactMethodError = document.querySelector("#contact-method-error");
  const instagramInput = document.querySelector("#instagram");
  const telegramInput = document.querySelector("#telegram");
  const instagramError = document.querySelector("#instagram-error");
  const telegramError = document.querySelector("#telegram-error");
  const trimmedName = nameInput.value.trim();
  let valid = true;

  status.textContent = "";
  clearFieldError(nameInput, nameError);
  clearFieldError(messageInput, messageError);
  contactMethodError.textContent = "";
  if (!trimmedName) {
    showError(nameInput, nameError, "Please enter your name.");
    valid = false;
  }
  if (!messageInput.value.trim()) {
    showError(messageInput, messageError, "Please enter a message.");
    valid = false;
  }

  const selected = new Set(contactMethodInputs.filter((input) => input.checked).map((input) => input.value));
  let instagram = "";
  let telegram = "";
  let whatsapp = "";
  let filledContactCount = 0;

  if (selected.has("instagram")) {
    const result = validateContactId({
      input: instagramInput,
      errorElement: instagramError,
      label: "Instagram username",
    });
    if (result === null) valid = false;
    else if (result) { instagram = result; filledContactCount += 1; }
  }
  if (selected.has("telegram")) {
    const result = validateContactId({
      input: telegramInput,
      errorElement: telegramError,
      label: "Telegram username",
    });
    if (result === null) valid = false;
    else if (result) { telegram = result; filledContactCount += 1; }
  }
  if (selected.has("whatsapp")) {
    const numberInput = document.querySelector("#whatsapp-number");
    if (numberInput.value.trim()) {
      const result = validateWhatsApp();
      if (result === null) valid = false;
      else { whatsapp = result; filledContactCount += 1; }
    }
  }

  if (filledContactCount === 0) {
    contactMethodError.textContent = "Please fill in at least one selected contact method.";
    valid = false;
  }
  if (!valid) {
    messageForm.querySelector('[aria-invalid="true"]')?.focus();
    return;
  }

  const data = {
    name: trimmedName,
    instagram,
    telegram,
    whatsapp,
    message: messageInput.value.trim(),
  };
  const submitButton = messageForm.querySelector('button[type="submit"]');
  submitButton.disabled = true;
  status.textContent = "Sending your message…";
  try {
    const result = await submitMessage(data);
    status.textContent = result.message;
    messageForm.reset();
    updateContactFields();
    messageCount.textContent = "0 / 500";
  } catch (error) {
    status.textContent = error instanceof Error
      ? error.message
      : "Your message could not be sent. Please try again.";
  } finally {
    submitButton.disabled = false;
  }
});
