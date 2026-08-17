import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import { MotionConfig } from "motion/react";
import "./index.css";
import App from "./App";
import { BrainProvider } from "./state/BrainContext";
import { TooltipProvider } from "./components/ui/tooltip";
import { ThemeProvider } from "./theme";

const queryClient = new QueryClient();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ThemeProvider>
      <MotionConfig reducedMotion="user">
        <TooltipProvider delayDuration={200}>
          <QueryClientProvider client={queryClient}>
            <BrainProvider>
              <BrowserRouter>
                <App />
              </BrowserRouter>
            </BrainProvider>
          </QueryClientProvider>
        </TooltipProvider>
      </MotionConfig>
    </ThemeProvider>
  </React.StrictMode>
);
