package io.globex.commerce.api;

import io.globex.commerce.BusinessException;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.*;

@RestControllerAdvice
public class Errors {
    public record ErrorBody(String code,String message) { }
    @ExceptionHandler(BusinessException.class)
    public ResponseEntity<ErrorBody> business(BusinessException error) {
        int status=error.code().equals("NOT_FOUND") ? 404 : error.code().equals("FORBIDDEN") ? 403 : 409;
        return ResponseEntity.status(status).body(new ErrorBody(error.code(),error.getMessage()));
    }
    @ExceptionHandler(MethodArgumentNotValidException.class)
    public ResponseEntity<ErrorBody> invalid(MethodArgumentNotValidException error) {
        return ResponseEntity.badRequest().body(new ErrorBody("INVALID_ARGUMENT","Invalid request fields"));
    }
    @ExceptionHandler(DataIntegrityViolationException.class)
    public ResponseEntity<ErrorBody> duplicate(DataIntegrityViolationException error) {
        return ResponseEntity.status(409).body(new ErrorBody("CONFLICT","Record already exists or violates a business constraint"));
    }
}
