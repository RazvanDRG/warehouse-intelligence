import { LoginPage } from "./features/auth/LoginPage";
import { signedOut } from "./features/auth/authSlice";
import { MapPage } from "./features/map/MapPage";
import { useAppDispatch, useAppSelector } from "./store";

export function App() {
  const signedIn = useAppSelector((state) => state.auth.token !== null);
  const dispatch = useAppDispatch();
  return (
    <>
      <header className="top">
        <h1>Warehouse Intelligence</h1>
        {signedIn && (
          <button type="button" onClick={() => dispatch(signedOut({ expired: false }))}>
            Sign out
          </button>
        )}
      </header>
      <main>{signedIn ? <MapPage /> : <LoginPage />}</main>
    </>
  );
}
