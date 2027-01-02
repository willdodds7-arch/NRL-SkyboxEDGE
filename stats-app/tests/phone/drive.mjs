// Uses the app from build.py on an Android emulator the way a person would, and stops at the first thing that is wrong.
//     node tests/phone/drive.mjs FOLDER        with build.py answering on port 8765, and one emulator running

import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const APP = "app.nrlmatchprep";
const OLDEST_WEBVIEW = 123; // as in MainActivity.java
const [folder, times = 1] = process.argv.slice(2); // times: how often to start as new and update, to catch what only goes wrong now and then
const adb = (...words) => execFileSync("adb", words, { maxBuffer: 1e9 }).toString().trim();
const shell = (...words) => adb("shell", ...words);
const wait = (time) => new Promise((done) => { setTimeout(done, time); });
let shots = 0;
const took = () => shell("logcat", "-d", "chromium:I", "*:S").split("\n").filter((line) => line.includes("Update, in ms")).map((line) => `TIME ${line.slice(line.indexOf("Update"), line.indexOf('", source'))}`).join("\n");
let opened = 0; // when the app was last opened
const since = (what) => console.log(`TIME ${what}: ${((Date.now() - opened) / 1000).toFixed(1)} s after it was opened`);
const picture = (name) => writeFileSync(`${folder}/${++shots}-${name}.png`, execFileSync("adb", ["exec-out", "screencap", "-p"], { maxBuffer: 1e9 }));

async function until(what, test, patience = 60000) {
  const start = Date.now();
  while (Date.now() - start < patience) {
    const found = await Promise.resolve().then(test).catch(() => null);
    if (found) { console.log(`ok  ${what} (${((Date.now() - start) / 1000).toFixed(1)} s)`); return found; }
    await wait(250);
  }
  picture("failed");
  throw new Error(`Not so after ${patience / 1000} s: ${what}`);
}

// Runs a script in the app's page, as if the person had just touched it: the back button passes over pages that opened without a touch.
// The test build lets a computer do this, and the real one does not.
async function inPage(script, patience = 10000) {
  const process = shell("pidof", APP).split(" ")[0];
  adb("forward", "tcp:9222", `localabstract:webview_devtools_remote_${process}`);
  const pages = await (await fetch("http://127.0.0.1:9222/json", { signal: AbortSignal.timeout(10000) })).json();
  const socket = new WebSocket(pages.find((page) => page.type === "page").webSocketDebuggerUrl);
  try {
    return await new Promise((done, failed) => {
      setTimeout(() => failed(new Error("no answer")), patience);
      socket.onerror = failed;
      socket.onopen = () => socket.send(JSON.stringify({ id: 1, method: "Runtime.evaluate", params: { expression: script, awaitPromise: true, returnByValue: true, userGesture: true } }));
      socket.onmessage = ({ data }) => {
        const answer = JSON.parse(data);
        if (answer.id === 1) answer.result.exceptionDetails ? failed(new Error(answer.result.exceptionDetails.text)) : done(answer.result.result.value);
      };
    });
  } finally { socket.close(); }
}
// What each of the page's workers has loaded so far, to see where one is stuck.
async function workers() {
  const pages = await (await fetch("http://127.0.0.1:9222/json", { signal: AbortSignal.timeout(10000) })).json();
  const socket = new WebSocket(pages.find((page) => page.type === "page").webSocketDebuggerUrl);
  const heard = [], look = `JSON.stringify([Math.round(performance.now()), ...performance.getEntriesByType("resource").map((each) => each.name.split("/").at(-1) + " " + Math.round(each.startTime) + "-" + Math.round(each.responseEnd))])`;
  socket.onopen = () => socket.send(JSON.stringify({ id: 1, method: "Target.setAutoAttach", params: { autoAttach: true, waitForDebuggerOnStart: false, flatten: true } }));
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data);
    if (message.method === "Target.attachedToTarget") {
      const { sessionId, targetInfo } = message.params;
      heard.push(`${targetInfo.type} ${targetInfo.url}`);
      socket.send(JSON.stringify({ id: 2, sessionId, method: "Runtime.enable" }));
      socket.send(JSON.stringify({ id: 3, sessionId, method: "Runtime.evaluate", params: { expression: look } }));
    } else if (message.id === 3) heard.push(message.result?.result?.value ?? data);
    else if (/consoleAPICalled|exceptionThrown/.test(message.method)) heard.push(data.slice(0, 1500));
  };
  await wait(10000);
  socket.close();
  return `workers\n${heard.join("\n")}`;
}
const says = (words) => inPage(`document.body.innerText.includes(${JSON.stringify(words)})`);
const press = (words) => inPage(`(() => { const found = [...document.querySelectorAll("a, button")].find((each) => each.offsetParent !== null || getComputedStyle(each).position === "fixed" ? each.textContent.includes(${JSON.stringify(words)}) : false); found?.click(); return Boolean(found); })()`);
const go = (address) => inPage(`(() => { const link = document.createElement("a"); link.href = ${JSON.stringify(address)}; document.body.append(link); link.click(); link.remove(); })()`);
async function python(when) {
  const asked = Date.now();
  await go("/leaderboards?season=2026&by=teams");
  await until(`a page made by Python opens, ${when}`, () => inPage(`document.title.includes("leaderboard")`), 120000);
  console.log(`TIME first page made by Python, ${when}: ${((Date.now() - asked) / 1000).toFixed(1)} s`);
}
async function update() {
  await until("the update finds the match that was played", () => says("1 new or corrected result"), 300000);
  since("update ready to show");
  picture("found");
  await inPage("window.before = true");
  await until("the button is pressed", () => press("1 new or corrected result"));
  await until("the page loads again", () => inPage("!window.before && document.readyState === 'complete'"));
  await until("the app says when it checked", () => says("Last checked with NRL.com"));
}
const open = () => { opened = Date.now(); return shell("am", "start", "-W", "-n", `${APP}/.MainActivity`); };
const close = () => shell("am", "force-stop", APP);
// When Android made the app's screen again, or stopped the app or the part of it that runs the page. Either loads the page anew.
const upsets = () => shell("logcat -b events -d").split("\n").filter((line) => /wm_relaunch|am_kill|am_proc_died|wm_on_destroy/.test(line) && /nrlmatchprep|sandboxed/.test(line)).map((line) => `EVENT ${line}`).join("\n");
// Closes another app's "isn't responding" message, such as the home screen's, because it takes the presses meant for ours.
function closeMessages() {
  const silent = shell("dumpsys", "window").match(/mCurrentFocus=.*Application Not Responding: ([\w.]+)/)?.[1];
  if (!silent) return false;
  if (silent === APP) throw new Error("The app is not responding");
  console.log(`Closing ${silent}, which is not responding`);
  shell("am", "force-stop", silent);
  return true;
}
const internet = (on) => { for (const kind of ["wifi", "data"]) shell("svc", kind, on ? "enable" : "disable"); };

try {
  adb("install", "-r", `${folder}/test.apk`);
  shell("logcat", "-c");
  const version = Number(shell("dumpsys", "webviewupdate").match(/Current WebView package[^\n]*?, (\d+)\./)?.[1]);
  console.log(`Android ${shell("getprop", "ro.build.version.release")}, WebView ${version}, ${shell("grep", "MemTotal", "/proc/meminfo")}`);
  console.log(open());

  if (version < OLDEST_WEBVIEW) {
    await wait(3000);
    picture("old-web-viewer");
    shell("uiautomator", "dump", "/sdcard/screen.xml");
    if (!shell("cat", "/sdcard/screen.xml").includes("too old to show the app")) throw new Error("The app does not ask for a newer web viewer");
    console.log("ok  asks for a newer web viewer");
  } else {
    await until("the first page opens", () => says("Storm"));
    since("first page");
    picture("first-page");
    await until("a team can be picked", () => press("Storm"));
    await until("its page opens", () => inPage(`location.hash.includes("MEL")`));
    picture("team");
    await update();
    await python("for the first time, after the update");
    picture("python");
    const back = () => shell("input", "keyevent", "KEYCODE_BACK");
    closeMessages();
    back();
    await until("the back button goes back", async () => {
      if (await inPage(`!document.title.includes("leaderboard")`)) return true;
      if (closeMessages()) back(); // the message took the press
      return false;
    });
    await inPage(`document.querySelector("[data-theme-switch]").click()`);
    await wait(1000);
    picture("light");

    internet(false);
    close();
    open();
    await until("it opens again without the internet, on the same team", () => inPage(`location.hash.includes("MEL")`));
    since("first page, second time");
    await until("in light mode, as it was left", () => inPage(`document.documentElement.dataset.theme === "light"`));
    await until("the new result is still there", () => inPage(`(async () => Object.keys(await window.phone.pages()).length > 5)()`));
    await inPage(`localStorage.removeItem("askAfter")`);
    await press("Check now"); // the app may have begun a check by itself, and then there is no such button
    await until("it says that it has no connection", () => says("Couldn't reach NRL.com"), 90000);
    picture("offline");
    internet(true);

    shell("settings", "put", "system", "accelerometer_rotation", "0");
    shell("settings", "put", "system", "user_rotation", "1");
    await wait(2000);
    picture("sideways");
    await until("turning the phone keeps the page", () => inPage(`location.hash.includes("MEL")`));
    shell("settings", "put", "system", "user_rotation", "0");

    const startAsNew = () => { close(); shell("pm", "clear", APP); open(); };
    if (times > 1) { adb("root"); await wait(3000); adb("wait-for-device"); }
    for (let time = 2; time <= times; time += 1) {
      close();
      shell("sync; echo 3 > /proc/sys/vm/drop_caches"); // so that it is as slow as the first time
      startAsNew();
      await until(`a new app opens, time ${time}`, () => press("Storm"));
      await update();
      await python(`for the first time, after the update, time ${time}`);
    }

    // And once where a page made by Python is opened at once, while the app is still starting.
    startAsNew();
    await until("a new app opens", () => press("Storm"));
    await python("before the update");
    await inPage("history.back()");
    await update();
    await python("after the update");
  }
  if (shell("logcat", "-d", "-b", "crash").includes(APP)) throw new Error("The app crashed");
  if (shell("logcat", "-d", "ActivityManager:E", "*:S").includes(`ANR in ${APP}`)) throw new Error("The app stopped responding at some point");
  console.log(took());
  console.log(upsets());
  console.log("All well");
} catch (problem) {
  console.log(String(problem));
  try { shell("true"); } catch {
    console.log("The emulator itself has stopped");
    writeFileSync(`${folder}/emulator-stopped`, "");
    process.exit(1);
  }
  console.log(took());
  console.log(upsets());
  console.log("page", await inPage(`(async () => JSON.stringify({ title: document.title, state: document.readyState, kept: await Promise.race([window.phone.pages().then((found) => found && Object.keys(found).length), new Promise((done) => { setTimeout(done, 2000, "no answer"); })]), app: [ready, waiting, broken, turn, asked, shown], loaded: performance.getEntriesByType("resource").map((each) => each.name.split("/").at(-1) + " " + Math.round(each.responseEnd)).join(", "), at: location.hash, says: [...document.querySelectorAll("[role=status]")].map((each) => each.innerText) }))()`).catch(String));
  console.log(await workers().catch(String));
  console.log("in front:", shell("dumpsys", "activity", "activities").match(/topResumedActivity=.*/)?.[0], "app:", shell("pidof", APP));
  console.log(shell("dumpsys", "window").match(/mCurrentFocus=.*/g)?.join(" "), "history:", await inPage("history.length").catch(String));
  shell("uiautomator dump /sdcard/screen.xml || true");
  console.log("on screen:", [...new Set([...shell("cat /sdcard/screen.xml || true").matchAll(/(?:text|content-desc)="([^"]+)"/g)].map((each) => each[1]))].slice(0, 25).join(" | "));
  console.log(shell("dumpsys", "meminfo", APP).split("\n").filter((line) => /TOTAL|Native Heap|GL mtrack/.test(line)).join("\n"), shell("cat", "/proc/meminfo").split("\n").slice(0, 3).join(" "));
  console.log(shell("logcat", "-d", "AndroidRuntime:E", "chromium:I", "lowmemorykiller:I", "ActivityManager:E", "InputDispatcher:W", "WindowManager:W", "DEBUG:I", "*:S").split("\n").slice(-60).join("\n"));
  process.exitCode = 1;
}
