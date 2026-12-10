class RequestError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function request(url, options, includeMessage = false) {
  const response = await fetch(url, options);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = typeof payload.detail === "string" ? payload.detail : "请求失败，请检查输入后重试。";
    throw new RequestError(response.status, message);
  }
  return includeMessage ? payload : payload.data;
}

function post(url, data, includeMessage = false) {
  return request(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  }, includeMessage);
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function showError(node, error) {
  node.textContent = error instanceof RequestError ? error.message : "连接失败，请稍后再试。";
}

function handleSessionError(node, error) {
  if (error.status === 401) {
    window.location.assign("/login.html");
    return;
  }
  showError(node, error);
}

const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 });
const rent = house => `${number.format(house.monthly_rent)} 元/月`;
const statusName = house => house.status === 1 ? "可预约" : "已租出";
const photoLabels = ["客厅", "卧室", "厨房"];
const studioPhotoLabels = ["室内全景", "睡眠区", "厨房"];
const photoNames = ["cover", "bedroom", "kitchen"];

function photoSet(house) {
  const monthlyRent = Number(house.monthly_rent);
  const decoration = house.decoration.trim();
  if (decoration.startsWith("毛坯")) return "unfinished";
  if (house.room_type.startsWith("1室0厅")) return "studio";
  if (house.room_type.startsWith("1室")) return "onebed";
  if (decoration.startsWith("精") && monthlyRent >= 3600) return "premium";
  if (monthlyRent >= 3400 && Number(house.area) >= 90) return "comfort";
  if (monthlyRent >= 3300 || (decoration.startsWith("精") && monthlyRent >= 2500)) return "mid";
  if (monthlyRent >= 3000) return "standard";
  return Number(house.total_floors) <= 6 ? "basic" : "plain";
}

function photoSource(set, photo) {
  return `/assets/images/gallery/${set}/${photo}.jpg`;
}

function setupPhotoGallery(house) {
  if (house.photos?.length) {
    document.querySelector("#gallery-source").textContent = "发布者上传";
    renderGallery(house.title, house.photos.map((url, index) => {
      const category = house.photo_categories?.[url];
      return { label: category || (index === 0 ? "封面" : `照片 ${index + 1}`), url };
    }));
    return;
  }
  const set = photoSet(house);
  const labels = set === "studio" ? studioPhotoLabels : photoLabels;
  renderGallery(house.title, photoNames.map((name, index) => ({
    label: labels[index], url: photoSource(set, name),
  })));
}

function renderGallery(title, photos) {
  const photo = document.querySelector("#house-image");
  const caption = document.querySelector("#house-image-caption");
  const thumbnails = document.querySelector("#house-photo-thumbnails");
  const error = document.querySelector("#project-photo-error");
  const buttons = photos.map(({ label, url }, index) => {
    const button = element("button", "", "gallery-thumbnail");
    button.type = "button";
    button.setAttribute("aria-controls", "house-image");
    const image = new Image(1024, 512);
    image.alt = "";
    image.loading = "lazy";
    image.src = url;
    button.append(image, element("span", label));
    button.addEventListener("click", () => selectPhoto(index));
    return button;
  });

  function selectPhoto(index) {
    const { label, url } = photos[index];
    if (error) error.hidden = true;
    photo.alt = `${title} · ${label}`;
    photo.src = url;
    caption.textContent = `${label} · ${index + 1} / ${photos.length}`;
    buttons.forEach((button, position) => button.setAttribute("aria-pressed", String(position === index)));
  }

  thumbnails.replaceChildren(...buttons);
  selectPhoto(0);
}

function setupExternalDetail() {
  const picker = document.querySelector("#project-room-type");
  const photo = document.querySelector("#house-image");
  const error = document.querySelector("#project-photo-error");
  const rooms = JSON.parse(document.querySelector("#project-room-data").textContent);
  function showRoom() {
    const room = rooms[Number(picker.value)];
    renderGallery(room.name, room.photos);
  }
  photo.addEventListener("error", () => { error.hidden = false; });
  picker.addEventListener("change", showRoom);
  showRoom();
  setupCatalogActions();
}

function setupCatalogActions() {
  const state = JSON.parse(document.querySelector("#catalog-actions").textContent);
  setupBooking(state);
  setupFavorite(state);
}

function setupLogin() {
  const form = document.querySelector("#login-form");
  const status = document.querySelector("#login-status");
  const button = form.querySelector("button");
  form.addEventListener("submit", async event => {
    event.preventDefault();
    button.disabled = true;
    status.textContent = "正在登录……";
    const fields = new FormData(form);
    try {
      await post("/api/auth/login", {
        phone: fields.get("phone").trim(),
        password: fields.get("password"),
        remember_me: fields.has("remember_me"),
      });
      window.location.assign("/houses.html");
    } catch (error) {
      showError(status, error);
      button.disabled = false;
    }
  });
}

function setupList() {
  const filters = document.querySelector("#filters");
  const aiForm = document.querySelector("#ai-search");
  const aiButton = aiForm.querySelector("button");
  const aiStatus = document.querySelector("#ai-status");
  const aiRecommendation = document.querySelector("#ai-recommendation");
  const aiTools = document.querySelector("#ai-tools");
  const aiSteps = document.querySelector("#ai-tool-steps");
  const status = document.querySelector("#list-status");
  const rows = document.querySelector("#house-list");
  let currentSearch = 0;

  function renderAgent(recommendation = "", trace = []) {
    aiRecommendation.textContent = recommendation;
    aiRecommendation.hidden = !recommendation;
    aiTools.hidden = !trace.length;
    aiTools.open = Boolean(trace.length);
    aiSteps.replaceChildren(...trace.map(step =>
      element("li", `${step.title} · ${step.input}。 ${step.result}`)
    ));
  }

  function render({ items, projects = [] }) {
    rows.replaceChildren(...[...items, ...projects].map(house => {
      const external = Boolean(house.project_id);
      const card = element("article", "", "house-card");
      const imageWrap = element("div", "", "card-image");
      const image = new Image(1024, 512);
      image.alt = "";
      image.loading = "lazy";
      image.src = house.cover || photoSource(photoSet(house), photoNames[0]);
      const state = element("span", external ? "官网公寓" : house.status === 1 ? "站内可预约" : statusName(house), "status-pill");
      if (!external && house.status !== 1) state.classList.add("status-muted");
      const imageLabel = external ? "房型展示图" : house.cover ? "发布者上传" : "示意图";
      imageWrap.append(image, state, element("span", imageLabel, "image-note"));

      const info = element("div", "", "card-content");
      const actions = element("div", "", "card-actions");
      const detail = element("a", "查看详情", "card-link");
      detail.href = external ? `/detail.html?project=${encodeURIComponent(house.project_id)}`
        : `/detail.html?id=${encodeURIComponent(house.house_id)}`;
      detail.setAttribute("aria-label", `查看详情 · ${house.title}`);
      const price = element("strong", `¥${number.format(external ? house.rent_from : house.monthly_rent)}`, "price");
      price.append(element("small", external ? "起 / 月" : "/ 月"));
      actions.append(price, detail);
      const area = external && house.area_min !== house.area_max
        ? `${number.format(house.area_min)}–${number.format(house.area_max)}`
        : number.format(external ? house.area_min : house.area);
      info.append(
        element("h3", house.title),
        element("p", external ? `${house.city}${house.district} · ${area} ㎡ · ${house.type_count} 个房型${house.publisher ? ` · 发布者 ${house.publisher}` : ""}`
          : `${house.district} · ${area} ㎡ · ${house.orientation}`, "card-meta"),
        actions,
      );
      card.append(imageWrap, info);
      return card;
    }));
    status.textContent = [
      projects.length && `${projects.length} 个官网公寓`,
      items.length && `${items.length} 套站内房源`,
    ].filter(Boolean).join(" · ") || "没有匹配的房源。";
  }

  async function filterList() {
    const search = ++currentSearch;
    const query = new URLSearchParams();
    for (const [key, value] of new FormData(filters)) {
      if (value) query.set(key, value);
    }
    rows.replaceChildren();
    status.textContent = "正在查询房源……";
    aiStatus.textContent = "";
    renderAgent();
    try {
      const data = await request(`/api/houses?${query}`);
      if (search === currentSearch) render(data);
    } catch (error) {
      if (search === currentSearch) handleSessionError(status, error);
    }
  }

  filters.addEventListener("submit", event => {
    event.preventDefault();
    filterList();
  });
  function syncDistricts() {
    const city = filters.elements.city.value;
    const district = filters.elements.district;
    for (const group of district.querySelectorAll("optgroup")) {
      group.disabled = Boolean(city && city !== group.dataset.city);
    }
    if (district.selectedOptions[0]?.parentElement.disabled) district.value = "";
  }

  filters.elements.city.addEventListener("change", syncDistricts);
  filters.addEventListener("reset", () => setTimeout(() => {
    syncDistricts();
    filterList();
  }, 0));
  aiForm.addEventListener("submit", async event => {
    event.preventDefault();
    const search = ++currentSearch;
    aiButton.disabled = true;
    aiStatus.textContent = "正在解析找房条件……";
    renderAgent();
    try {
      const data = await post("/api/ai/house-search", { message: new FormData(aiForm).get("message") });
      if (search !== currentSearch) return;
      const lines = [];
      if (data.applied_conditions.length) lines.push(`筛选条件为 ${data.applied_conditions.join("、")}。`);
      if (data.unchecked_conditions.length) lines.push(`暂无法核实 ${data.unchecked_conditions.join("、")}。`);
      lines.push(data.message);
      aiStatus.textContent = lines.join(" ");
      renderAgent(data.recommendation, data.tool_trace);
      render(data);
      if (!data.applied_conditions.length) status.textContent = "";
    } catch (error) {
      if (search === currentSearch) handleSessionError(aiStatus, error);
    } finally {
      if (search === currentSearch && status.textContent === "正在查询房源……") {
        status.textContent = "可使用上方筛选查看房源。";
      }
      aiButton.disabled = false;
    }
  });
  const city = new URLSearchParams(window.location.search).get("city");
  if ([...filters.elements.city.options].some(option => option.value === city)) {
    filters.elements.city.value = city;
  }
  syncDistricts();
  filterList();
}

function setupBooking(house) {
  const form = document.querySelector("#booking-form");
  const help = document.querySelector("#booking-help");
  const options = house.booking_options;
  if (!options) {
    help.textContent = "请用普通用户账号预约看房。";
    return;
  }

  const dateInput = form.elements.booking_date;
  const timeInput = form.elements.time_slot;
  const button = form.querySelector("button");
  const status = document.querySelector("#booking-status");
  help.textContent = `请至少提前 ${options.lead_hours} 小时选择时段，按北京时间显示。`;
  dateInput.min = options.first_date;
  dateInput.value = options.first_date;

  function updateSlots() {
    const slots = dateInput.value === options.first_date ? options.first_day_slots : options.slots;
    const selected = timeInput.value;
    timeInput.replaceChildren(...slots.map(slot => new Option(slot, slot)));
    if (slots.includes(selected)) timeInput.value = selected;
  }

  updateSlots();
  dateInput.addEventListener("change", updateSlots);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    button.disabled = true;
    status.textContent = "正在提交预约……";
    const fields = new FormData(form);
    try {
      const booking = await post("/api/bookings", {
        ...(house.catalog_ref ? { catalog_ref: house.catalog_ref } : { house_id: house.house_id }),
        booking_date: fields.get("booking_date"),
        time_slot: fields.get("time_slot"),
        contact_phone: fields.get("contact_phone").trim(),
      });
      status.textContent = `预约成功，等待发布者确认。预约编号 ${booking.booking_id}。`;
    } catch (error) {
      handleSessionError(status, error);
    } finally {
      button.disabled = false;
    }
  });
  form.hidden = false;
}

async function setupDetail() {
  const id = new URLSearchParams(window.location.search).get("id");
  const status = document.querySelector("#detail-status");
  if (!id || !/^[1-9][0-9]*$/.test(id)) {
    status.textContent = "请从房源列表选择一套房源。";
    return;
  }
  try {
    const house = await request(`/api/houses/${id}`);
    document.title = `${house.title} - 安居租房系统`;
    document.querySelector("#house-title").textContent = house.title;
    document.querySelector("#house-rent").textContent = rent(house);
    document.querySelector("#house-terms").textContent = house.payment_terms;
    document.querySelector("#house-address").textContent = house.address;
    if (house.publisher) {
      const attribution = document.querySelector("#house-publisher");
      const link = attribution.querySelector("a");
      link.href = `/profile.html?user_id=${house.publisher.user_id}`;
      link.textContent = house.publisher.nickname;
      attribution.hidden = false;
    }
    const houseStatus = document.querySelector("#house-status");
    houseStatus.textContent = statusName(house);
    houseStatus.classList.toggle("status-muted", house.status !== 1);
    setupPhotoGallery(house);
    const facilities = house.facilities.split(/[、,，;]/).map(item => item.trim()).filter(Boolean);
    document.querySelector("#house-facilities").replaceChildren(
      ...facilities.map(item => element("span", item)),
      ...(!facilities.length ? [element("p", "暂无配套信息")] : []),
    );
    document.querySelector("#house-description").textContent = house.description;
    const facts = [
      ["户型", house.room_type], ["面积", `${number.format(house.area)} ㎡`],
      ["楼层", `${house.floor_no}/${house.total_floors} 层`], ["朝向", house.orientation],
      ["装修", house.decoration], ["电梯", house.has_elevator ? "有" : "无"],
      ["可入住", house.available_date], ["看房方式", house.viewing_method],
    ];
    document.querySelector("#house-facts").replaceChildren(
      ...facts.map(([label, value]) => {
        const item = document.createElement("div");
        item.append(element("dt", label), element("dd", value));
        return item;
      }),
    );
    setupBooking(house);
    setupFavorite(house);
    status.hidden = true;
    document.querySelector("#house-detail").hidden = false;
  } catch (error) {
    handleSessionError(status, error);
  }
}

function setupFavorite(house) {
  const button = document.querySelector("#favorite-button");
  if (!button) return;
  const status = document.querySelector("#favorite-status");
  let favorite = house.favorite;
  const url = house.catalog_ref ? `/api/catalog/${house.catalog_ref}/favorite` : `/api/houses/${house.house_id}/favorite`;
  button.textContent = favorite ? "取消收藏" : "收藏房源";
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const result = await post(url, { favorite: !favorite }, true);
      favorite = result.data.favorite;
      button.textContent = favorite ? "取消收藏" : "收藏房源";
      status.textContent = result.message;
    } catch (error) {
      handleSessionError(status, error);
    } finally {
      button.disabled = false;
    }
  });
}

const flash = document.querySelector("#action-message");
const currentLocation = window.location.pathname + window.location.search;
for (const link of document.querySelectorAll(".app-nav nav a")) {
  const currentPath = window.location.pathname;
  const detailParent = currentPath === "/detail.html" && link.pathname === "/houses.html";
  const contractParent = currentPath === "/contract.html" && link.pathname === "/contracts.html";
  if (link.pathname === currentPath || detailParent || contractParent) link.setAttribute("aria-current", "page");
}
const flashKey = `action:${currentLocation}`;
const storedMessage = sessionStorage.getItem(flashKey);
if (storedMessage) {
  sessionStorage.removeItem(flashKey);
  flash.textContent = storedMessage;
  flash.hidden = false;
}

function setupUploadPreviews(input) {
  const container = document.querySelector("#upload-photo-list");
  const template = document.querySelector("#upload-photo-template");
  let previewUrls = [];
  input.addEventListener("change", () => {
    previewUrls.forEach(url => URL.revokeObjectURL(url));
    previewUrls = [];
    container.replaceChildren();
    const files = Array.from(input.files);
    container.hidden = files.length === 0 || files.length > 8;
    if (container.hidden) return;
    files.forEach((file, index) => {
      const preview = template.content.cloneNode(true);
      const image = preview.querySelector("img");
      if (file.size <= 5 * 1024 * 1024) {
        image.src = URL.createObjectURL(file);
        previewUrls.push(image.src);
      }
      preview.querySelector("span").textContent = index === 0 ? "第 1 张（封面）" : `第 ${index + 1} 张`;
      container.append(preview);
    });
  });
}

function setupChat() {
  const thread = document.querySelector("[data-chat-peer]");
  const peer = thread?.dataset.chatPeer;
  const contactsStatus = document.querySelector("#contacts-status");
  const contactsList = document.querySelector("#chat-contacts");
  const filters = [...document.querySelectorAll("[data-chat-filter]")];
  const unreadTotal = document.querySelector("[data-unread-total]");
  const requestTotal = document.querySelector("[data-request-total]");
  const clock = new Intl.DateTimeFormat("zh-CN", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Shanghai" });
  const calendar = new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "numeric", day: "numeric", timeZone: "Asia/Shanghai" });
  const shortCalendar = new Intl.DateTimeFormat("zh-CN", { month: "numeric", day: "numeric", timeZone: "Asia/Shanghai" });
  const filterContacts = {
    messages: contact => Boolean(contact.last_sent_at),
    friends: contact => contact.is_friend,
    strangers: contact => !contact.is_friend && Boolean(contact.last_sent_at),
    requests: contact => contact.incoming,
  };
  const emptyText = { messages: "暂无会话", friends: "暂无好友", strangers: "暂无陌生人消息", requests: "暂无好友申请" };
  let contacts = [];
  let version;
  let filter = "messages";
  let loadingContacts = false;

  function setCount(node, count) {
    node.textContent = count > 99 ? "99+" : String(count);
    node.hidden = count === 0;
  }

  function renderContact(contact) {
    const link = element("a", "", "chat-contact");
    link.href = filter === "requests" ? `/profile.html?user_id=${contact.user_id}`
      : `/chat.html?peer=${contact.user_id}`;
    if (filter !== "requests" && String(contact.user_id) === peer) link.setAttribute("aria-current", "page");
    if (contact.has_avatar) {
      const avatar = new Image(42, 42);
      avatar.className = "chat-avatar";
      avatar.alt = "";
      avatar.src = `/media/avatar/${contact.user_id}`;
      link.append(avatar);
    } else {
      const avatar = element("span", Array.from(contact.nickname)[0], "chat-avatar chat-avatar-placeholder");
      avatar.setAttribute("aria-hidden", "true");
      link.append(avatar);
    }
    const summary = element("div", "", "chat-contact-summary");
    summary.append(element("strong", contact.nickname, "chat-contact-name"));
    if (filter === "requests") {
      summary.append(element("span", "请求添加你为好友", "chat-contact-preview"));
    } else if (contact.last_body) {
      const preview = contact.last_sent_by_me ? `我：${contact.last_body}` : contact.last_body;
      summary.append(element("span", preview, "chat-contact-preview"));
    }
    link.append(summary);
    if (filter !== "requests" && contact.last_sent_at) {
      const meta = element("div", "", "chat-contact-meta");
      const date = new Date(contact.last_sent_at);
      const timestamp = calendar.format(date) === calendar.format(new Date()) ? clock.format(date) : shortCalendar.format(date);
      const time = element("time", timestamp);
      time.dateTime = contact.last_sent_at;
      time.title = `${calendar.format(date)} ${clock.format(date)}`;
      meta.append(time);
      if (contact.unread_count) {
        const badge = element("span", "", "chat-unread");
        badge.setAttribute("aria-label", `${contact.unread_count} 条未读消息`);
        setCount(badge, contact.unread_count);
        meta.append(badge);
      }
      link.append(meta);
    }
    return link;
  }

  function renderContacts() {
    const visible = contacts.filter(filterContacts[filter]).map(renderContact);
    contactsList.replaceChildren(...(visible.length ? visible : [element("p", emptyText[filter], "chat-empty")]));
    setCount(unreadTotal, contacts.reduce((total, contact) => total + contact.unread_count, 0));
    setCount(requestTotal, contacts.filter(filterContacts.requests).length);
  }

  for (const button of filters) {
    button.addEventListener("click", () => {
      filter = button.dataset.chatFilter;
      filters.forEach(item => item.setAttribute("aria-pressed", String(item === button)));
      renderContacts();
    });
  }

  async function refreshContacts() {
    if (loadingContacts) return;
    loadingContacts = true;
    try {
      const latestContacts = await request("/api/chat/contacts");
      contactsStatus.textContent = "";
      const latestVersion = JSON.stringify(latestContacts);
      if (version === latestVersion) return;
      contacts = latestContacts;
      version = latestVersion;
      renderContacts();
    } catch (error) {
      handleSessionError(contactsStatus, error);
    } finally {
      loadingContacts = false;
    }
  }

  refreshContacts();
  window.setInterval(() => { if (!document.hidden) refreshContacts(); }, 4500);
  if (!thread) return;

  const api = `/api/chat/${peer}/messages`;
  const history = document.querySelector("#chat-history");
  const messages = document.querySelector("#chat-messages");
  const older = document.querySelector("#older-messages");
  const form = document.querySelector("#message-form");
  const status = document.querySelector("#chat-status");
  const timeFormat = new Intl.DateTimeFormat("zh-CN", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Shanghai",
  });
  let oldest, latest;
  let loadingThread = false;
  let readThrough = 0;
  let acknowledging = false;

  const isAtBottom = () => history.scrollHeight - history.clientHeight - history.scrollTop < 55;

  async function acknowledgeThread() {
    if (document.hidden || !isAtBottom() || !latest || latest <= readThrough || acknowledging) return;
    const through = latest;
    acknowledging = true;
    try {
      await post(`/api/chat/${peer}/read`, { through_id: through });
      readThrough = through;
      await refreshContacts();
    } catch (error) {
      if (error.status === 401) handleSessionError(status, error);
    } finally {
      acknowledging = false;
    }
  }

  history.addEventListener("scroll", acknowledgeThread, { passive: true });
  document.addEventListener("visibilitychange", acknowledgeThread);

  function renderMessage(message) {
    const row = element("article", "", `chat-message${message.mine ? " chat-mine" : ""}`);
    const date = new Date(message.sent_at);
    const time = element("time", timeFormat.format(date));
    time.dateTime = message.sent_at;
    row.append(element("p", message.body, "preserve-lines"), time);
    return row;
  }

  async function refreshThread(forceScroll = false) {
    if (loadingThread) return;
    loadingThread = true;
    try {
      const stayAtBottom = forceScroll || !latest || isAtBottom();
      const recent = await request(latest ? `${api}?after=${latest}` : api);
      if (!latest) older.hidden = !recent.more;
      if (recent.messages.length) {
        oldest ??= recent.messages[0].message_id;
        latest = recent.messages.at(-1).message_id;
        messages.querySelector(".chat-empty")?.remove();
        messages.append(...recent.messages.map(renderMessage));
      } else if (!latest && !messages.firstChild) {
        messages.append(element("p", "还没有聊天记录。", "chat-empty"));
      }
      status.textContent = "";
      if (stayAtBottom) history.scrollTop = history.scrollHeight;
      acknowledgeThread();
    } catch (error) {
      handleSessionError(status, error);
    } finally {
      loadingThread = false;
    }
  }

  older.addEventListener("click", async () => {
    older.disabled = true;
    try {
      const previous = await request(`${api}?before=${oldest}`);
      const height = history.scrollHeight;
      const top = history.scrollTop;
      messages.prepend(...previous.messages.map(renderMessage));
      if (previous.messages.length) oldest = previous.messages[0].message_id;
      older.hidden = !previous.more;
      history.scrollTop = top + history.scrollHeight - height;
    } catch (error) {
      handleSessionError(status, error);
    } finally {
      older.disabled = false;
    }
  });

  form.addEventListener("submit", async event => {
    event.preventDefault();
    const field = form.elements.body;
    const body = field.value.trim();
    if (!body) return;
    const button = form.querySelector("button");
    button.disabled = true;
    status.textContent = "";
    try {
      await post(api, { body });
      if (field.value.trim() === body) field.value = "";
      await refreshThread(true);
      await refreshContacts();
    } catch (error) {
      handleSessionError(status, error);
    } finally {
      button.disabled = false;
      field.focus();
    }
  });
  refreshThread();
  window.setInterval(() => { if (!document.hidden) refreshThread(); }, 3000);
}

for (const form of document.querySelectorAll("form[data-api]")) {
  if (form.elements.photos) setupUploadPreviews(form.elements.photos);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const status = form.querySelector("[data-form-status]");
    const formData = new FormData(form, event.submitter);
    const body = Object.fromEntries(formData);
    const photos = Array.from(form.elements.photos?.files || []);
    delete body.photos;
    for (const checkbox of form.querySelectorAll('input[type="checkbox"][name]')) {
      body[checkbox.name] = checkbox.checked;
    }
    if ("confirm_password" in body) {
      if (body.password !== body.confirm_password) {
        status.textContent = "两次输入的密码不一致。";
        form.elements.confirm_password.focus();
        return;
      }
      delete body.confirm_password;
    }
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) return;
    if (photos.length > 8 || photos.some(photo => photo.size > 5 * 1024 * 1024)) {
      status.textContent = "最多上传 8 张照片，每张不超过 5 MB。";
      return;
    }
    const buttons = Array.from(form.querySelectorAll('button[type="submit"]'));
    buttons.forEach(button => { button.disabled = true; });
    status.textContent = "正在提交……";
    try {
      let result;
      if (form.hasAttribute("data-multipart")) {
        result = await request(form.dataset.api, { method: "POST", body: formData }, true);
      } else if (photos.length) {
        const upload = new FormData();
        upload.set("listing", JSON.stringify(body));
        photos.forEach(photo => upload.append("photos", photo));
        form.querySelectorAll("#upload-photo-list select").forEach(select => {
          upload.append("photo_categories", select.value);
        });
        result = await request(form.dataset.photoApi, { method: "POST", body: upload }, true);
      } else {
        result = await post(form.dataset.api, body, true);
      }
      if (form.dataset.output === "code") {
        status.textContent = `模拟签署码 ${result.data.code}，五分钟内有效。`;
        return;
      }
      const target = form.dataset.next || currentLocation;
      sessionStorage.setItem(`action:${target}`, result.message);
      window.location.assign(target);
    } catch (error) {
      handleSessionError(status, error);
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
  });
}

const logout = document.querySelector("#logout");
if (logout) {
  logout.addEventListener("click", async () => {
    logout.disabled = true;
    try {
      await post("/api/auth/logout");
      window.location.assign("/login.html");
    } catch {
      logout.disabled = false;
      logout.textContent = "重试退出";
    }
  });
}

const pages = {
  login: setupLogin, houses: setupList, detail: setupDetail, "external-detail": setupExternalDetail,
  "catalog-detail": setupCatalogActions,
  chat: setupChat,
};
pages[document.body.dataset.page]?.();
