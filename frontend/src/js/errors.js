/**
 * Error raised by every API call, real or mocked.
 *
 * `status` is the HTTP status code, or 0 when no response arrived
 * (timeout or network failure). `message` is safe to show to the user.
 */
export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}
