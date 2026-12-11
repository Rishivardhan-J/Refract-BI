import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import { SharePage } from "./components/SharePage";
import "./styles/index.css";

const share = window.location.pathname.match(/^\/s\/([\w-]{10,100})\/?$/);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={new QueryClient()}>
      {share ? <SharePage token={share[1]} /> : <App />}
    </QueryClientProvider>
  </React.StrictMode>,
);
