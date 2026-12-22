// Hosted routes own the Supabase session. Never decode or persist a legacy JWT.
export const loadUser = () => () => {};
export const loginUser = () => () => { throw new Error('Use owner sign-in'); };
export const registerUser = () => () => { throw new Error('Registration is closed'); };
export const logoutUser = () => () => { throw new Error('Use owner sign-out'); };
