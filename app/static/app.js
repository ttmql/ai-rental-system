class RequestError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

async function request(url, options) {
  const response = await fetch(url, options);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    const message = typeof payload.detail === "string" ? payload.detail : "请求失败，请检查输入后重试。";
    throw new RequestError(response.status, message);
  }
  return payload.data;
}

function post(url, data) {
  return request(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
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
  const status = document.querySelector("#list-status");
  const rows = document.querySelector("#house-list");
  let currentSearch = 0;

  function render(items) {
    rows.replaceChildren(...items.map(house => {
      const row = document.createElement("tr");
      const info = element("td", "");
      info.append(
        element("strong", house.title),
        element("div", `${house.district} · ${number.format(house.area)} ㎡ · ${house.orientation}`, "gray"),
      );
      const actions = element("td", "");
      const detail = element("a", "查看详情");
      detail.href = `/detail.html?id=${encodeURIComponent(house.house_id)}`;
      actions.append(detail);
      row.append(info, element("td", rent(house), "price"), element("td", statusName(house)), actions);
      return row;
    }));
    status.textContent = items.length ? `共 ${items.length} 套房源` : "没有匹配的房源。";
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
    try {
      const data = await request(`/api/houses?${query}`);
      if (search === currentSearch) render(data.items);
    } catch (error) {
      if (search === currentSearch) handleSessionError(status, error);
    }
  }

  filters.addEventListener("submit", event => {
    event.preventDefault();
    filterList();
  });
  filters.addEventListener("reset", () => setTimeout(filterList, 0));
  aiForm.addEventListener("submit", async event => {
    event.preventDefault();
    const search = ++currentSearch;
    aiButton.disabled = true;
    aiStatus.textContent = "正在解析找房条件……";
    try {
      const data = await post("/api/ai/house-search", { message: new FormData(aiForm).get("message") });
      if (search !== currentSearch) return;
      if (data.criteria) {
        const { district, max_rent, rooms } = data.criteria;
        const labels = [district, max_rent && `月租不超过 ${max_rent} 元`, rooms && `${rooms} 室`].filter(Boolean);
        aiStatus.textContent = `识别条件：${labels.join("、")}。 ${data.message}`;
        render(data.items);
      } else {
        aiStatus.textContent = data.message;
      }
    } catch (error) {
      if (search === currentSearch) handleSessionError(aiStatus, error);
    } finally {
      if (search === currentSearch && status.textContent === "正在查询房源……") {
        status.textContent = "可使用上方筛选查看房源。";
      }
      aiButton.disabled = false;
    }
  });
  filterList();
}

function setupBooking(house) {
  const form = document.querySelector("#booking-form");
  const help = document.querySelector("#booking-help");
  const options = house.booking_options;
  if (!options) {
    help.textContent = house.status === 3 ? "该房源已租出，暂不可预约。" : "请用租客账号预约看房。";
    return;
  }

  const dateInput = form.elements.booking_date;
  const timeInput = form.elements.time_slot;
  const button = form.querySelector("button");
  const status = document.querySelector("#booking-status");
  help.textContent = `看房需至少提前 ${options.lead_hours} 小时预约，时段按北京时间显示。`;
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
        house_id: house.house_id,
        booking_date: fields.get("booking_date"),
        time_slot: fields.get("time_slot"),
        contact_phone: fields.get("contact_phone").trim(),
      });
      status.textContent = `预约成功，预约编号 ${booking.booking_id}，看房时间 ${booking.booking_date} ${booking.time_slot.slice(0, 5)}。`;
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
    document.querySelector("#house-address").textContent = `${house.address} · ${statusName(house)}`;
    document.querySelector("#house-facilities").textContent = house.facilities;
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
    status.hidden = true;
    document.querySelector("#house-detail").hidden = false;
  } catch (error) {
    handleSessionError(status, error);
  }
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

const pages = { login: setupLogin, houses: setupList, detail: setupDetail };
pages[document.body.dataset.page]?.();
