import { configureStore, type Middleware } from "@reduxjs/toolkit";
import { useDispatch, useSelector } from "react-redux";

import { wiApi } from "./api/wiApi";
import { authReducer, signedIn, signedOut } from "./features/auth/authSlice";
import { forgetToken, loadToken, saveToken } from "./features/auth/tokenStorage";

/** Keeps the tab's token in step with the store, and drops cached answers so the next user never sees them. */
const session: Middleware = (api) => (next) => (action) => {
  const result = next(action);
  if (signedIn.match(action)) {
    saveToken(action.payload);
  }
  if (signedOut.match(action)) {
    forgetToken();
    api.dispatch(wiApi.util.resetApiState());
  }
  return result;
};

export function createStore() {
  return configureStore({
    reducer: { auth: authReducer, [wiApi.reducerPath]: wiApi.reducer },
    middleware: (defaults) => defaults().concat(session, wiApi.middleware),
    preloadedState: { auth: { token: loadToken(), expired: false } },
  });
}

export type AppStore = ReturnType<typeof createStore>;
export type RootState = ReturnType<AppStore["getState"]>;
export const useAppDispatch = useDispatch.withTypes<AppStore["dispatch"]>();
export const useAppSelector = useSelector.withTypes<RootState>();
