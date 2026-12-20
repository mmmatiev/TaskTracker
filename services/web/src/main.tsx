import { useState } from "react";
import { createRoot } from "react-dom/client";
import "./tokens.css";
import "./style.css";

function App() {
  const [message, setMessage] = useState("GET /api/v1/demo/hello");
  const [loading, setLoading] = useState(false);

  async function checkApi() {
    setLoading(true);
    try {
      const response = await fetch("/api/v1/demo/hello", {
        cache: "no-store",
        signal: AbortSignal.timeout(8000),
      });
      if (response.status === 404) {
        setMessage("Демонстрация отключена");
        return;
      }
      if (!response.ok || (await response.json()).message !== "hello-world")
        throw new Error();
      setMessage("200 · hello-world");
    } catch {
      setMessage("Нет ответа от API. Попробуйте ещё раз.");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="app">
      <header>
        <div className="brand">
          <span className="mark" aria-hidden="true">
            ↗
          </span>
          <span>Axis Vector</span>
        </div>
        <span className="stage">Проверка запуска</span>
      </header>
      <main>
        <div className="eyebrow">
          <span className="dot" /> ОБЩЕЕ ПРОСТРАНСТВО
        </div>
        <h1>
          Ваши задачи и агенты
          <br />
          <span>в одном календаре.</span>
        </h1>
        <p>
          Стартовая страница открыта. Проверьте, отвечает ли сервер на запрос из
          браузера.
        </p>
        <div className="notice">
          <button type="button" disabled={loading} onClick={checkApi}>
            {loading ? "Проверяем…" : "Проверить API"}
          </button>
          <output aria-live="polite">{message}</output>
        </div>
      </main>
      <footer>
        <span>AXIS VECTOR</span>
        <span>Этап 2 · Базовая инфраструктура</span>
      </footer>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
