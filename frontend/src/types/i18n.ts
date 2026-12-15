export type UiErrorCode =
  | 'UNAUTHORIZED'
  | 'FORBIDDEN'
  | 'NOT_FOUND'
  | 'VALIDATION_ERROR'
  | 'NETWORK_ERROR'
  | 'REQUEST_TIMEOUT'
  | 'SERVER_ERROR'
  | 'REQUEST_FAILED'
  | 'DEMO_LOGIN_FAILED'
  | 'UNKNOWN_ERROR';

export type ErrorMessageKey = `errorKeys.${string}`;
