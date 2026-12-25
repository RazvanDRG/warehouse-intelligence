import { createSlice, type PayloadAction } from "@reduxjs/toolkit";

export interface AuthState {
  token: string | null;
  /** True when the API refused the token, so the sign-in page can say why it is showing. */
  expired: boolean;
}

const initialState: AuthState = { token: null, expired: false };

const authSlice = createSlice({
  name: "auth",
  initialState,
  reducers: {
    signedIn: (_, action: PayloadAction<string>) => ({ token: action.payload, expired: false }),
    signedOut: (_, action: PayloadAction<{ expired: boolean }>) => ({ token: null, expired: action.payload.expired }),
  },
});

export const { signedIn, signedOut } = authSlice.actions;
export const authReducer = authSlice.reducer;
